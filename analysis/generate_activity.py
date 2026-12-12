"""Drive the real dispatch logic with simulated passengers and drivers.

seed_bulk.py loads completed trips directly, so it produces no dispatch notifications and no
behavior events. This script goes through app.services instead: it scatters drivers around
Taipei (Redis + driver_location_reported events), lets passengers check nearby drivers, book,
and has drivers accept or reject, so H3 ring expansion, unavailable requests, cancellations,
payments, ratings and the analytics outbox are all produced by the same code the website uses.

Usage (PostgreSQL + Redis running, tables initialized):
    python analysis/generate_activity.py --sessions 600
    python analytics_cli.py sync        # push the outbox to MongoDB
"""
import argparse
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402
from werkzeug.security import generate_password_hash  # noqa: E402

from app import analytics, create_app, db as dbm, services as svc  # noqa: E402

# (name, lat, lng, passenger demand weight, driver supply weight)
HOTSPOTS = (
    ("台北車站", 25.0478, 121.5170, 18, 16),
    ("信義區", 25.0340, 121.5645, 16, 14),
    ("公館", 25.0150, 121.5360, 12, 10),
    ("西門町", 25.0422, 121.5079, 10, 8),
    ("中山", 25.0526, 121.5204, 10, 9),
    ("松山機場", 25.0697, 121.5522, 7, 6),
    ("內湖科技園區", 25.0805, 121.5750, 8, 3),
    ("南港展覽館", 25.0553, 121.6176, 6, 2),
    ("木柵動物園", 24.9983, 121.5810, 5, 1),
    ("北投", 25.1320, 121.4986, 5, 1),
    ("士林夜市", 25.0880, 121.5241, 8, 4),
)
COMMENTS = {5: "很準時，服務很好。", 4: "整體順利。", 3: "還可以。", 2: "等待較久。", 1: "體驗不佳。"}


def jitter(rng, lat, lng, km=0.9):
    return lat + rng.gauss(0, km / 111), lng + rng.gauss(0, km / 101)


def weighted_spot(rng, column):
    return rng.choices(HOTSPOTS, weights=[h[column] for h in HOTSPOTS])[0]


def ensure_accounts(conn, passengers, drivers):
    pw = generate_password_hash("activity-demo-1234")
    pids, dids = [], []
    with conn.transaction():
        for kind, count, out in (("passenger", passengers, pids), ("driver", drivers, dids)):
            for n in range(1, count + 1):
                email = f"activity-{kind}-{n:03d}@example.com"
                conn.execute("""INSERT INTO app_user(phone_number,email,name,password)
                                VALUES (%s,%s,%s,%s) ON CONFLICT(email) DO NOTHING""",
                             (f"09{n:08d}", email, f"活動{'乘客' if kind == 'passenger' else '司機'} {n:03d}", pw))
                uid = conn.execute("SELECT user_id FROM app_user WHERE email=%s", (email,)).fetchone()["user_id"]
                if kind == "passenger":
                    conn.execute("INSERT INTO passenger(user_id) VALUES (%s) ON CONFLICT DO NOTHING", (uid,))
                else:
                    conn.execute("""INSERT INTO driver(user_id, license_no) VALUES (%s,%s)
                                    ON CONFLICT DO NOTHING""", (uid, f"ACT-{n:03d}"))
                    conn.execute("""INSERT INTO vehicle(license_plate,driver_id,brand,model,color,is_in_use)
                                    VALUES (%s,%s,%s,%s,%s,TRUE) ON CONFLICT DO NOTHING""",
                                 (f"ACT-{n:04d}", uid, random.choice(["Toyota", "Honda", "Nissan", "Ford"]),
                                  random.choice(["Altis", "Civic", "Sentra", "Focus"]),
                                  random.choice(["白", "黑", "銀", "藍"])))
                out.append(uid)
    return pids, dids


def scatter_drivers(conn, locations, rng, driver_ids):
    for driver_id in driver_ids:
        _, lat, lng, _, _ = weighted_spot(rng, 4)
        svc.update_location(conn, locations, driver_id, *jitter(rng, lat, lng, km=1.2))
    conn.execute("UPDATE driver SET status='available' WHERE user_id=ANY(%s) AND status='offline'", (driver_ids,))


def nearby_check(conn, locations, passenger_id, lat, lng):
    """Same computation as POST /api/passenger/nearby."""
    pickup_h3 = svc.cell(lat, lng)
    disk = set(svc.h3.grid_disk(pickup_h3, svc.MAX_RINGS))
    count = sum(c in disk for c in svc.available_driver_cells(conn, locations).values())
    return analytics.record(conn, "availability_searched", passenger_id=passenger_id, pickup_h3=pickup_h3,
                            search_radius=svc.MAX_RINGS, candidate_count=count)


def run_session(conn, locations, rng, passenger_id):
    _, lat, lng, _, _ = weighted_spot(rng, 3)
    plat, plng = jitter(rng, lat, lng)
    _, dlat, dlng, _, _ = weighted_spot(rng, 3)
    dlat, dlng = jitter(rng, dlat, dlng)
    search_id = nearby_check(conn, locations, passenger_id, plat, plng) if rng.random() < 0.8 else None
    if rng.random() < 0.25:          # only looked at the map
        return "browse"
    rid = svc.create_request(conn, locations, passenger_id, plat, plng, dlat, dlng, "cash", search_id=search_id)
    while True:
        req = conn.execute("SELECT status FROM ride_request WHERE request_id=%s", (rid,)).fetchone()
        if req["status"] != "pending":
            break
        if rng.random() < 0.04:
            svc.cancel_request(conn, passenger_id, rid)
            return "cancelled_pending"
        offers = [r["driver_id"] for r in conn.execute(
            "SELECT driver_id FROM dispatch_notification WHERE request_id=%s AND response_status='pending'",
            (rid,)).fetchall()]
        rng.shuffle(offers)
        accepted = False
        for driver_id in offers:
            if rng.random() < 0.45:
                svc.respond(conn, locations, driver_id, rid, True)
                accepted = True
                break
        if not accepted:
            for driver_id in offers:
                state = conn.execute("SELECT status FROM ride_request WHERE request_id=%s", (rid,)).fetchone()
                if state["status"] != "pending":
                    break
                svc.respond(conn, locations, driver_id, rid, False)
    if req["status"] != "matched":
        return req["status"]
    trip = conn.execute("SELECT trip_id, driver_id FROM trip WHERE request_id=%s", (rid,)).fetchone()
    if rng.random() < 0.08:
        if rng.random() < 0.5:
            svc.advance_trip(conn, trip["driver_id"], trip["trip_id"])  # driver already arrived
        svc.cancel_request(conn, passenger_id, rid)
        return "cancelled_matched"
    for _ in range(3):
        svc.advance_trip(conn, trip["driver_id"], trip["trip_id"])
    for role, user_id in (("passenger", passenger_id), ("driver", trip["driver_id"])):
        if rng.random() < 0.7:
            score = rng.choices([5, 4, 3, 2, 1], weights=[55, 25, 10, 6, 4])[0]
            svc.rate(conn, user_id, role, trip["trip_id"], score, COMMENTS[score])
    return "completed"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sessions", type=int, default=600)
    parser.add_argument("--passengers", type=int, default=60)
    parser.add_argument("--drivers", type=int, default=40)
    parser.add_argument("--seed", type=int, default=20)
    args = parser.parse_args()
    load_dotenv(ROOT / ".env")
    app = create_app()
    locations = app.extensions["driver_locations"]
    rng = random.Random(args.seed)
    outcomes = {}
    with dbm.connect(app.config["DATABASE_URL"]) as conn:
        pids, dids = ensure_accounts(conn, args.passengers, args.drivers)
        for n in range(args.sessions):
            if n % 15 == 0:      # drivers move; refresh well within the Redis TTL
                scatter_drivers(conn, locations, rng, dids)
            try:
                result = run_session(conn, locations, rng, rng.choice(pids))
            except svc.ServiceError as e:
                result = f"error: {e}"
            outcomes[result] = outcomes.get(result, 0) + 1
        conn.execute("UPDATE driver SET status='offline' WHERE user_id=ANY(%s) AND status='available'", (dids,))
    print(outcomes)


if __name__ == "__main__":
    main()
