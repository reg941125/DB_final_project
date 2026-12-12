"""Fire conflicting operations at the same instant and check that the database keeps them consistent.

Scenario 1: N drivers accept the same ride request at once -> exactly one trip.
Scenario 2: one passenger submits N ride requests at once (e.g. many tabs) -> exactly one request.

Each thread has its own PostgreSQL connection (like separate HTTP requests) and all threads
start together behind a barrier. Uses the activity-* accounts from generate_activity.py.

    python analysis/concurrency_demo.py --threads 10
"""
import argparse
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

from app import create_app, db as dbm, services as svc  # noqa: E402

PICKUP = (25.0340, 121.5645)      # 台北 101
DEST = (25.0478, 121.5170)        # 台北車站


def race(n, work):
    barrier = threading.Barrier(n)
    results = [None] * n

    def run(i):
        conn = dbm.connect(URL)
        try:
            barrier.wait()
            start = time.perf_counter()
            try:
                results[i] = ("ok", work(conn, i), time.perf_counter() - start)
            except svc.ServiceError as e:
                results[i] = ("refused", str(e), time.perf_counter() - start)
        finally:
            conn.close()

    threads = [threading.Thread(target=run, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return results


def summary(results):
    ok = [r for r in results if r[0] == "ok"]
    refused = [r for r in results if r[0] == "refused"]
    print(f"  成功 {len(ok)}，被拒 {len(refused)}；最慢一筆 {max(r[2] for r in results) * 1000:.1f} ms")
    for message in sorted({r[1] for r in refused}):
        print(f"  被拒訊息：{message}")


def main():
    global URL
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--threads", type=int, default=10)
    args = parser.parse_args()
    load_dotenv(ROOT / ".env")
    app = create_app()
    URL = app.config["DATABASE_URL"]
    locations = app.extensions["driver_locations"]
    conn = dbm.connect(URL)
    drivers = [r["user_id"] for r in conn.execute(
        """SELECT d.user_id FROM driver d JOIN app_user u USING(user_id)
           WHERE u.email LIKE 'activity-driver-%%' AND d.status <> 'busy' ORDER BY 1 LIMIT %s""",
        (args.threads,)).fetchall()]
    passenger = conn.execute("""SELECT p.user_id FROM passenger p JOIN app_user u USING(user_id)
                                WHERE u.email='activity-passenger-001@example.com'""").fetchone()["user_id"]
    if len(drivers) < args.threads:
        raise SystemExit("請先執行 analysis/generate_activity.py 建立模擬帳號。")
    if active := svc.active_request(conn, passenger):
        svc.cancel_request(conn, passenger, active["request_id"])
    for d in drivers:
        locations.set(d, *PICKUP)
    conn.execute("UPDATE driver SET status='available' WHERE user_id=ANY(%s)", (drivers,))
    try:
        rid = svc.create_request(conn, locations, passenger, *PICKUP, *DEST, "cash")
        notified = conn.execute("SELECT count(*) AS n FROM dispatch_notification WHERE request_id=%s",
                                (rid,)).fetchone()["n"]
        print(f"情境一：{args.threads} 位司機同時接受請求 {rid}（已通知 {notified} 位）")
        summary(race(args.threads, lambda c, i: svc.respond(c, locations, drivers[i], rid, True)))
        trips = conn.execute("SELECT count(*) AS n FROM trip WHERE request_id=%s", (rid,)).fetchone()["n"]
        busy = conn.execute("SELECT count(*) AS n FROM driver WHERE user_id=ANY(%s) AND status='busy'",
                            (drivers,)).fetchone()["n"]
        print(f"  資料庫：此請求的行程 {trips} 筆、忙碌中司機 {busy} 位")
        svc.cancel_request(conn, passenger, rid)

        print(f"情境二：同一位乘客同時送出 {args.threads} 筆叫車")
        summary(race(args.threads, lambda c, i: svc.create_request(c, locations, passenger, *PICKUP, *DEST, "cash")))
        active = conn.execute("""SELECT count(*) AS n FROM ride_request
                                 WHERE passenger_id=%s AND status='pending'""", (passenger,)).fetchone()["n"]
        print(f"  資料庫：此乘客進行中的請求 {active} 筆")
        if req := svc.active_request(conn, passenger):
            svc.cancel_request(conn, passenger, req["request_id"])
    finally:
        conn.execute("UPDATE driver SET status='offline' WHERE user_id=ANY(%s) AND status='available'", (drivers,))
        conn.close()


if __name__ == "__main__":
    main()
