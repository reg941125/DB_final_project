"""Generate a year of realistic ride-hailing history and load it into PostgreSQL and MongoDB.

The history is simulated in time order instead of copied from a template:
  * demand follows weekday / weekend hourly curves, Friday nights, rainy days and platform growth;
  * passengers have a home and a workplace, heavy-tailed activity levels, sign-up and churn dates,
    so mornings flow from residential areas to business districts and evenings flow back;
  * drivers work shifts, move with their last drop-off and are matched with the same H3 ring search
    as the website (ring 1..3 around the pickup cell, all free drivers in the ring are notified,
    each accepts with their own probability), so peaks in low-supply areas fail naturally;
  * trips get pickup ETAs, distance- and traffic-dependent ride times, cash payments and ratings
    that depend on driver quality and waiting time.

Behavior events for the same history (searches, ring checks, results, driver positions) are written
to MongoDB `booking_events`, as if the history had been migrated from an older system.

    python seed_bulk.py                      # 260,000 request attempts, 3,000 passengers, 340 drivers
    python seed_bulk.py --requests 50000 --no-mongo
"""

import argparse
import math
import os
import random
import uuid
from datetime import datetime, timedelta
from pathlib import Path

import h3
import psycopg
from dotenv import load_dotenv
from werkzeug.security import generate_password_hash

from app import db
from app.services import H3_RES, MAX_RINGS, estimate_fare, haversine_km

DEMO_PASSWORD = "bulk-demo-1234"

# name, lat, lng, passenger homes, workplaces, driver bases, nightlife
ZONES = (
    ("台北車站", 25.0478, 121.5170, 6, 15, 16, 2),
    ("信義區", 25.0340, 121.5645, 8, 25, 14, 5),
    ("公館", 25.0150, 121.5360, 15, 2, 8, 2),
    ("西門町", 25.0422, 121.5079, 6, 3, 8, 5),
    ("中山", 25.0526, 121.5204, 10, 15, 10, 4),
    ("松山機場", 25.0697, 121.5522, 3, 5, 6, 0),
    ("內湖科技園區", 25.0805, 121.5750, 8, 20, 6, 0),
    ("南港展覽館", 25.0553, 121.6176, 5, 10, 2, 0),
    ("木柵", 24.9983, 121.5810, 10, 0, 3, 0),
    ("北投", 25.1320, 121.4986, 10, 0, 3, 0),
    ("士林", 25.0880, 121.5241, 12, 2, 5, 3),
    ("大安森林公園", 25.0334, 121.5349, 8, 4, 6, 2),
    ("松山車站", 25.0499, 121.5775, 9, 5, 6, 4),
    ("景美", 24.9933, 121.5407, 8, 2, 3, 2),
    ("板橋車站", 25.0142, 121.4638, 12, 10, 9, 4),
    ("新埔", 25.0235, 121.4682, 10, 3, 4, 2),
    ("三重", 25.0557, 121.4836, 11, 4, 5, 1),
    ("蘆洲", 25.0915, 121.4645, 8, 2, 3, 1),
    ("新莊", 25.0361, 121.4520, 10, 5, 5, 2),
    ("永和頂溪", 25.0138, 121.5154, 11, 3, 5, 3),
    ("中和景安", 24.9939, 121.5051, 10, 4, 5, 1),
    ("新店大坪林", 24.9831, 121.5413, 9, 5, 4, 1),
    ("土城海山", 24.9852, 121.4488, 8, 3, 3, 1),
    ("淡水老街", 25.1703, 121.4389, 6, 2, 3, 3),
)
AIRPORT = 5
WEEKDAY_HOURS = (2, 1.2, .6, .4, .4, .8, 2.5, 6, 8, 5, 3, 3, 3.5, 3, 2.8, 3, 3.5, 6, 7.5, 5.5, 4, 3.5, 3, 2.5)
WEEKEND_HOURS = (3.5, 2.5, 1.5, .8, .5, .5, .8, 1.2, 1.8, 2.5, 3.5, 4, 4.5, 4.5, 4.5, 4.5, 4.5, 5, 5, 5, 4.5, 4.5, 4.5, 4)
DAY_FACTOR = (1.0, 1.0, 1.0, 1.05, 1.2, 0.95, 0.8)          # Mon..Sun
SHIFTS = {"day": range(5, 17), "evening": [*range(14, 24), 0, 1], "night": [*range(19, 24), *range(0, 7)]}
BRANDS = (("Toyota", "Altis"), ("Toyota", "Corolla Cross"), ("Honda", "Civic"), ("Honda", "CR-V"),
          ("Nissan", "Sentra"), ("Ford", "Focus"), ("Mazda", "3"), ("Lexus", "ES"), ("Tesla", "Model 3"))
COLORS = ("白", "黑", "銀", "灰", "藍", "紅")
COMMENTS = {5: ("很準時，服務很好。", "開車很穩，推薦！", "車內乾淨舒適。", ""),
            4: ("整體順利。", "還不錯。", ""),
            3: ("還可以。", "等了有點久。", ""),
            2: ("等待時間太長。", "路線繞遠路。"),
            1: ("體驗不佳。", "態度不好。")}
P_COMMENTS = {5: ("乘客很準時。", "很有禮貌。", ""), 4: ("順利。", ""), 3: ("上車點不好找。", ""),
              2: ("讓司機等很久。",), 1: ("態度不佳。",)}


def jitter(rng, lat, lng, km):
    return lat + rng.gauss(0, km / 111), lng + rng.gauss(0, km / 101)


class Passenger:
    __slots__ = ("uid", "home", "work", "weight", "since", "until", "manner")


class Driver:
    __slots__ = ("uid", "base", "zone", "shift", "off_days", "busy_until", "idle_since",
                 "accept", "quality", "plate", "since")


def build_people(rng, args, start, end, first_uid):
    homes = [z[3] for z in ZONES]
    works = [z[4] for z in ZONES]
    bases = [z[5] for z in ZONES]
    passengers, drivers = [], []
    uid = first_uid
    for _ in range(args.passengers):
        p = Passenger()
        p.uid, uid = uid, uid + 1
        p.home = rng.choices(range(len(ZONES)), homes)[0]
        p.work = rng.choices(range(len(ZONES)), works)[0]
        p.weight = rng.lognormvariate(0, 1.1)
        p.since = start - timedelta(days=60) + timedelta(days=rng.uniform(0, (end - start).days + 30))
        p.since = min(p.since, end - timedelta(days=20))
        p.until = end
        if rng.random() < 0.25:     # churned passengers stop riding at some point
            p.until = p.since + timedelta(days=rng.uniform(30, 300))
        p.manner = min(5, max(3.2, rng.gauss(4.6, 0.3)))
        passengers.append(p)
    for n in range(args.drivers):
        d = Driver()
        d.uid, uid = uid, uid + 1
        d.base = d.zone = rng.choices(range(len(ZONES)), bases)[0]
        d.shift = rng.choices(("day", "evening", "night", "weekend"), (45, 30, 15, 10))[0]
        d.off_days = set(rng.sample(range(7), rng.choice((1, 2)))) if d.shift != "weekend" else {0, 1, 2, 3}
        d.busy_until = d.idle_since = start
        d.accept = rng.uniform(0.5, 0.9)
        d.quality = min(4.95, max(3.6, rng.gauss(4.5, 0.25)))
        d.plate = f"BULK-{n + 1:04d}"
        d.since = start - timedelta(days=rng.uniform(30, 400))
        drivers.append(d)
    return passengers, drivers


def on_shift(d, t):
    if t.weekday() in d.off_days:
        return False
    if d.shift == "weekend":
        return 10 <= t.hour or t.hour < 2
    return t.hour in SHIFTS[d.shift]


def request_times(rng, args, start):
    """Daily volume with growth, weekday factor, rain and noise; hours from the daily curve."""
    days = []
    for i in range(args.days):
        day = start + timedelta(days=i)
        rain = rng.random() < 0.15
        w = (0.7 + 0.6 * i / args.days) * DAY_FACTOR[day.weekday()] * (1.35 if rain else 1) * rng.uniform(.9, 1.1)
        days.append((day, w))
    total = sum(w for _, w in days)
    times = []
    for day, w in days:
        weekend = day.weekday() >= 5
        curve = list(WEEKEND_HOURS if weekend else WEEKDAY_HOURS)
        if day.weekday() == 4:
            for h in range(20, 24):
                curve[h] *= 1.4
        for h in rng.choices(range(24), curve, k=round(args.requests * w / total)):
            times.append(day + timedelta(hours=h, seconds=rng.randrange(3600)))
    times.sort()
    return times


def trip_purpose(rng, p, t):
    """Origin and destination zone for a passenger at time t."""
    weekday, h = t.weekday() < 5, t.hour
    r = rng.random()
    if r < 0.05:
        return (AIRPORT, p.home) if rng.random() < 0.5 else (p.home, AIRPORT)
    if weekday and 6 <= h < 10 and r < 0.75 and p.work != p.home:
        return p.home, p.work
    if weekday and 16 <= h < 21 and r < 0.7 and p.work != p.home:
        return p.work, p.home
    if (h >= 20 or h < 3) and r < 0.6:
        spot = rng.choices(range(len(ZONES)), [z[6] for z in ZONES])[0]
        return (spot, p.home) if h < 3 or h >= 23 else (p.home, spot)
    a = p.home if rng.random() < 0.5 else rng.choices(range(len(ZONES)), [z[3] + z[4] for z in ZONES])[0]
    b = rng.choices(range(len(ZONES)), [z[3] + z[4] + z[6] for z in ZONES])[0]
    return a, b


def simulate(rng, args, passengers, drivers, start, ids, *, record_events=True):
    near = [[j for j, b in enumerate(ZONES) if haversine_km(a[1], a[2], b[1], b[2]) < 4.0] for a in ZONES]
    cum, total = [], 0
    for p in passengers:
        total += p.weight
        cum.append(total)
    import bisect

    def pick_passenger(t):
        for _ in range(30):
            p = passengers[bisect.bisect(cum, rng.random() * total)]
            if p.since <= t <= p.until:
                return p
        return None

    rows = {k: [] for k in ("request", "dispatch", "trip", "payment", "rating")}
    events = []
    rid, tid, pay_id, rating_id = ids

    def event(kind, t, **fields):
        if not record_events:
            return None
        events.append({"_id": str(uuid.uuid4()), "schema_version": 1, "event_type": kind,
                       "occurred_at": t - timedelta(hours=8), **fields})     # stored as UTC
        return events[-1]["_id"]

    for t in request_times(rng, args, start):
        p = pick_passenger(t)
        if p is None:
            continue
        a, b = trip_purpose(rng, p, t)
        plat, plng = jitter(rng, ZONES[a][1], ZONES[a][2], 0.9)
        dlat, dlng = jitter(rng, ZONES[b][1], ZONES[b][2], 0.9)
        km = haversine_km(plat, plng, dlat, dlng)
        if km < 0.8:
            continue
        pickup_h3 = h3.latlng_to_cell(plat, plng, H3_RES)
        fare = estimate_fare(plat, plng, dlat, dlng)

        # free drivers near the pickup, with their ring distance
        cands = {}
        for d in drivers:
            if d.busy_until > t or not on_shift(d, t) or d.since > t:
                continue
            if t - d.idle_since > timedelta(minutes=45):
                d.zone = d.base                 # idle drivers drift back to their usual area
            if d.zone not in near[a]:
                continue
            dcell = h3.latlng_to_cell(*jitter(rng, ZONES[d.zone][1], ZONES[d.zone][2], 1.0), H3_RES)
            try:
                ring = h3.grid_distance(pickup_h3, dcell)
            except Exception:
                continue
            if ring <= MAX_RINGS:
                cands[d] = (max(ring, 1), dcell)

        rid += 1
        search_id = None
        if rng.random() < 0.6:
            search_id = event("availability_searched", t - timedelta(minutes=rng.uniform(1, 8)),
                              passenger_id=p.uid, pickup_h3=pickup_h3, search_radius=MAX_RINGS,
                              candidate_count=len(cands))
        if rng.random() < 0.35:                 # another passenger only looks at the map
            other = pick_passenger(t)
            if other:
                event("availability_searched", t, passenger_id=other.uid, pickup_h3=pickup_h3,
                      search_radius=MAX_RINGS, candidate_count=len(cands))
        event("request_created", t, request_id=rid, pickup_h3=pickup_h3,
              **({"search_id": search_id} if search_id else {}))

        status, cancelled_at, winner, clock = "unavailable", None, None, t
        notified = set()
        cancel_pending = rng.random() < 0.03
        for radius in range(1, MAX_RINGS + 1):
            batch = [d for d, (ring, _) in cands.items() if ring <= radius and d not in notified]
            event("search_checked", clock, request_id=rid, pickup_h3=pickup_h3,
                  search_radius=radius, candidate_count=len(batch))
            if not batch:
                continue
            rng.shuffle(batch)
            batch = batch[:8]
            replies = []
            for d in batch:
                notified.add(d)
                event("driver_location_reported", clock, driver_id=d.uid, driver_h3=cands[d][1])
                replies.append((d, clock + timedelta(seconds=rng.uniform(3, 28)), rng.random() < d.accept))
            accepted = sorted((r for r in replies if r[2]), key=lambda r: r[1])
            if cancel_pending:
                cancelled_at = clock + timedelta(seconds=rng.uniform(5, 25))
                for d, _, _ in replies:
                    rows["dispatch"].append((rid, d.uid, clock, cancelled_at, "expired"))
                status = "cancelled"
                break
            if accepted:
                winner, won_at, _ = accepted[0]
                for d, at, yes in replies:
                    if d is winner:
                        rows["dispatch"].append((rid, d.uid, clock, won_at, "accepted"))
                    elif at < won_at and not yes:
                        rows["dispatch"].append((rid, d.uid, clock, at, "rejected"))
                    else:
                        rows["dispatch"].append((rid, d.uid, clock, won_at, "expired"))
                clock, status = won_at, "matched"
                break
            last = clock
            for d, at, _ in replies:
                timed_out = rng.random() < 0.25
                done = clock + timedelta(seconds=30) if timed_out else at
                rows["dispatch"].append((rid, d.uid, clock, done, "expired" if timed_out else "rejected"))
                last = max(last, done)
            clock = last

        trip_status = None
        if status == "matched":
            tid += 1
            ring = cands[winner][0]
            eta = timedelta(minutes=max(1.5, rng.gauss(2.5 + 2.5 * ring, 1.5)))
            arrived = clock + eta
            if rng.random() < 0.025 + 0.01 * ring:          # passenger cancels after matching
                status, trip_status = "cancelled", "cancelled"
                at_pickup = rng.random() < 0.35
                cancelled_at = arrived + timedelta(minutes=rng.uniform(1, 4)) if at_pickup \
                    else clock + eta * rng.uniform(0.2, 0.9)
                rows["trip"].append((tid, rid, winner.uid, winner.plate, arrived if at_pickup else None,
                                     None, None, fare, "cancelled"))
                winner.busy_until = winner.idle_since = cancelled_at
            else:
                trip_status = "completed"
                started = arrived + timedelta(minutes=rng.uniform(0.5, 3))
                speed = 17 if t.weekday() < 5 and t.hour in (7, 8, 9, 17, 18, 19) else 26
                ride = timedelta(minutes=max(3, km * 1.3 / speed * 60 * rng.uniform(0.85, 1.25)))
                ended = started + ride
                rows["trip"].append((tid, rid, winner.uid, winner.plate, arrived, started, ended, fare, "completed"))
                pay_id += 1
                rows["payment"].append((pay_id, tid, ended, fare, "succeeded", "cash"))
                wait_penalty = 0.6 if eta > timedelta(minutes=10) else 0
                if rng.random() < 0.85:
                    s = round(min(5, max(1, rng.gauss(winner.quality - wait_penalty, 0.6))))
                    rating_id += 1
                    rows["rating"].append((rating_id, tid, "passenger", s, rng.choice(COMMENTS[s]) or None,
                                           ended + timedelta(minutes=rng.uniform(1, 120))))
                if rng.random() < 0.75:
                    s = round(min(5, max(1, rng.gauss(p.manner, 0.5))))
                    rating_id += 1
                    rows["rating"].append((rating_id, tid, "driver", s, rng.choice(P_COMMENTS[s]) or None,
                                           ended + timedelta(minutes=rng.uniform(1, 180))))
                winner.busy_until = winner.idle_since = ended
                winner.zone = b
            if trip_status == "completed":
                event("matched", clock, request_id=rid, driver_id=winner.uid, trip_id=tid, pickup_h3=pickup_h3)
            else:
                event("matched", clock, request_id=rid, driver_id=winner.uid, trip_id=tid, pickup_h3=pickup_h3)
                event("request_cancelled", cancelled_at, request_id=rid, pickup_h3=pickup_h3)
        elif status == "cancelled":
            event("request_cancelled", cancelled_at, request_id=rid, pickup_h3=pickup_h3)
        else:
            event("request_unavailable", clock, request_id=rid, pickup_h3=pickup_h3)
        rows["request"].append((rid, p.uid, t, round(plat, 6), round(plng, 6), round(dlat, 6), round(dlng, 6),
                                fare, "matched" if trip_status == "completed" else status, cancelled_at))
    return rows, events


def seconds(rows):
    """timestamp(0) columns: drop microseconds so COPY stores whole seconds."""
    for row in rows:
        yield tuple(v.replace(microsecond=0) if isinstance(v, datetime) else v for v in row)


def copy(cur, table, columns, rows):
    with cur.copy(f"COPY {table} ({', '.join(columns)}) FROM STDIN") as cp:
        for row in seconds(rows):
            cp.write_row(row)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--requests", type=int, default=260_000)
    parser.add_argument("--passengers", type=int, default=3_000)
    parser.add_argument("--drivers", type=int, default=340)
    parser.add_argument("--days", type=int, default=365)
    parser.add_argument("--seed", type=int, default=115)
    parser.add_argument("--no-mongo", action="store_true", help="只寫入 PostgreSQL")
    args = parser.parse_args()
    load_dotenv(Path(__file__).with_name(".env"))
    rng = random.Random(args.seed)
    url = db.default_url()
    end = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    start = end - timedelta(days=args.days)

    with db.connect(url) as conn:
        try:
            if conn.execute("SELECT 1 FROM app_user WHERE email LIKE 'bulk-%%' LIMIT 1").fetchone():
                raise SystemExit("展示帳號已存在，這次沒有寫入任何資料。要重建請先執行 python run.py --reset。")
        except psycopg.errors.UndefinedTable:
            raise SystemExit("請先啟動專案，讓 PostgreSQL 建好資料表後再執行。") from None
        nxt = conn.execute("""SELECT (SELECT coalesce(max(user_id), 0) FROM app_user) AS u,
                                     (SELECT coalesce(max(request_id), 0) FROM ride_request) AS r,
                                     (SELECT coalesce(max(trip_id), 0) FROM trip) AS t,
                                     (SELECT coalesce(max(payment_id), 0) FROM payment) AS p,
                                     (SELECT coalesce(max(rating_id), 0) FROM rating) AS g""").fetchone()
        passengers, drivers = build_people(rng, args, start, end, nxt["u"] + 1)
        print("模擬中……")
        rows, events = simulate(rng, args, passengers, drivers, start,
                                (nxt["r"], nxt["t"], nxt["p"], nxt["g"]), record_events=not args.no_mongo)

        pw = generate_password_hash(DEMO_PASSWORD)
        users = [(p.uid, f"09{p.uid:08d}", f"bulk-passenger-{i + 1:04d}@example.com", f"展示乘客 {i + 1:04d}", pw,
                  p.since - timedelta(days=1)) for i, p in enumerate(passengers)]
        users += [(d.uid, f"09{d.uid:08d}", f"bulk-driver-{i + 1:04d}@example.com", f"展示司機 {i + 1:04d}", pw,
                   d.since) for i, d in enumerate(drivers)]
        vehicles = []
        for d in drivers:
            brand, model = rng.choice(BRANDS)
            vehicles.append((d.plate, d.uid, brand, model, rng.choice(COLORS), True, None))
            if rng.random() < 0.15:
                brand, model = rng.choice(BRANDS)
                vehicles.append((d.plate + "B", d.uid, brand, model, rng.choice(COLORS), False,
                                 end - timedelta(days=rng.uniform(1, 200)) if rng.random() < 0.4 else None))
        print("寫入 PostgreSQL……")
        with conn.transaction(), conn.cursor() as cur:
            copy(cur, "app_user", ("user_id", "phone_number", "email", "name", "password", "created_at"), users)
            copy(cur, "passenger", ("user_id",), [(p.uid,) for p in passengers])
            copy(cur, "driver", ("user_id", "license_no", "status"),
                 [(d.uid, f"BULK-LIC-{i + 1:04d}", "offline") for i, d in enumerate(drivers)])
            copy(cur, "vehicle", ("license_plate", "driver_id", "brand", "model", "color", "is_in_use", "deleted_at"),
                 vehicles)
            copy(cur, "ride_request", ("request_id", "passenger_id", "request_time", "pickup_latitude",
                                       "pickup_longitude", "destination_latitude", "destination_longitude",
                                       "estimated_fare", "status", "cancelled_at"), rows["request"])
            copy(cur, "dispatch_notification", ("request_id", "driver_id", "notified_at", "responded_at",
                                                "response_status"), rows["dispatch"])
            copy(cur, "trip", ("trip_id", "request_id", "driver_id", "license_plate", "arrived_at", "start_time",
                               "end_time", "fare", "status"), rows["trip"])
            copy(cur, "payment", ("payment_id", "trip_id", "payment_time", "amount", "payment_status",
                                  "payment_type"), rows["payment"])
            copy(cur, "rating", ("rating_id", "trip_id", "type", "score", "comment", "created_at"), rows["rating"])
            for table, column in (("app_user", "user_id"), ("ride_request", "request_id"), ("trip", "trip_id"),
                                  ("payment", "payment_id"), ("rating", "rating_id")):
                cur.execute(f"SELECT setval(pg_get_serial_sequence('{table}', '{column}'), "
                            f"(SELECT max({column}) FROM {table}))")
        conn.execute("ANALYZE")
    print("、".join(f"{k} {len(v):,} 筆" for k, v in rows.items()))

    if not args.no_mongo:
        from pymongo import MongoClient
        client = MongoClient(os.getenv("MONGODB_URI", "mongodb://127.0.0.1:27017"), serverSelectionTimeoutMS=3000)
        collection = client[os.getenv("MONGODB_DATABASE", "ride_hailing_analytics")]["booking_events"]
        print("寫入 MongoDB……")
        for i in range(0, len(events), 20_000):
            collection.insert_many(events[i:i + 20_000], ordered=False)
        collection.create_index("search_id")
        collection.create_index("request_id")
        collection.create_index([("event_type", 1), ("pickup_h3", 1)])
        print(f"booking_events {len(events):,} 筆")
    print(f"乘客登入：bulk-passenger-0001@example.com / {DEMO_PASSWORD}")


if __name__ == "__main__":
    main()
