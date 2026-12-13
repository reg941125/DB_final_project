"""Index / SQL-rewrite benchmark for the history pages (the heaviest queries the website runs).

Each variant runs inside its own transaction: indexes are created or dropped there and the
transaction is rolled back afterwards, so the schema is left unchanged (PostgreSQL DDL is
transactional). Every query runs once to warm the cache, then RUNS times with
EXPLAIN (ANALYZE) and the reported "Execution Time" is collected.

    python analysis/benchmark.py            # all cases (the no-index cases take minutes)
    python analysis/benchmark.py --quick    # skip the slow "A" cases
"""
import statistics
import sys
from pathlib import Path

import psycopg
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.db import default_url  # noqa: E402

RUNS = 5

# Driver history page (app/__init__.py driver_records) as the site runs it.
DRIVER_LATERAL = """
SELECT t.*, r.request_time, r.pickup_latitude, r.pickup_longitude, r.destination_latitude,
       r.destination_longitude, r.estimated_fare, r.passenger_id,
       u.name AS passenger_name, v.brand, v.model, v.color, p.payment_status, p.payment_time, p.payment_type,
       given.score AS given_score, received.score AS received_score
FROM trip t JOIN ride_request r USING(request_id)
JOIN app_user u ON u.user_id=r.passenger_id
LEFT JOIN vehicle v ON v.license_plate=t.license_plate
LEFT JOIN LATERAL (
    SELECT payment_status, payment_time, payment_type FROM payment
    WHERE trip_id=t.trip_id ORDER BY payment_id DESC LIMIT 1
) p ON TRUE
LEFT JOIN rating given ON given.trip_id=t.trip_id AND given.type='driver'
LEFT JOIN rating received ON received.trip_id=t.trip_id AND received.type='passenger'
WHERE t.driver_id=%(driver)s
ORDER BY r.request_time DESC, t.trip_id DESC"""

# Rewrite: pick each trip's latest payment once with DISTINCT ON, then hash-join it.
DRIVER_DISTINCT_ON = """
SELECT t.*, r.request_time, r.pickup_latitude, r.pickup_longitude, r.destination_latitude,
       r.destination_longitude, r.estimated_fare, r.passenger_id,
       u.name AS passenger_name, v.brand, v.model, v.color, p.payment_status, p.payment_time, p.payment_type,
       given.score AS given_score, received.score AS received_score
FROM trip t JOIN ride_request r USING(request_id)
JOIN app_user u ON u.user_id=r.passenger_id
LEFT JOIN vehicle v ON v.license_plate=t.license_plate
LEFT JOIN (
    SELECT DISTINCT ON (trip_id) trip_id, payment_status, payment_time, payment_type
    FROM payment ORDER BY trip_id, payment_id DESC
) p ON p.trip_id=t.trip_id
LEFT JOIN rating given ON given.trip_id=t.trip_id AND given.type='driver'
LEFT JOIN rating received ON received.trip_id=t.trip_id AND received.type='passenger'
WHERE t.driver_id=%(driver)s
ORDER BY r.request_time DESC, t.trip_id DESC"""

# Passenger history page (app/__init__.py passenger_records).
PASSENGER_LATERAL = """
SELECT r.*, t.trip_id, t.driver_id, t.status AS trip_status, t.start_time, t.end_time,
       t.fare, t.license_plate, u.name AS driver_name, v.brand, v.model, v.color,
       p.payment_status, p.payment_time, p.payment_type, given.score AS given_score, received.score AS received_score
FROM ride_request r LEFT JOIN trip t ON t.request_id=r.request_id
LEFT JOIN app_user u ON u.user_id=t.driver_id
LEFT JOIN vehicle v ON v.license_plate=t.license_plate
LEFT JOIN LATERAL (
    SELECT payment_status, payment_time, payment_type FROM payment
    WHERE trip_id=t.trip_id ORDER BY payment_id DESC LIMIT 1
) p ON TRUE
LEFT JOIN rating given ON given.trip_id=t.trip_id AND given.type='passenger'
LEFT JOIN rating received ON received.trip_id=t.trip_id AND received.type='driver'
WHERE r.passenger_id=%(passenger)s
ORDER BY r.request_id DESC"""

# Driver's received-reviews list: needs trip(driver_id) to avoid scanning all trips.
DRIVER_REVIEWS = """
SELECT g.*, u.name AS reviewer_name FROM rating g JOIN trip t USING(trip_id)
JOIN ride_request r USING(request_id) JOIN app_user u ON u.user_id=r.passenger_id
WHERE t.driver_id=%(driver)s AND g.type='passenger' ORDER BY g.created_at DESC"""

# Driver page polls this every 3 s (app/__init__.py driver_state): the driver's current trip.
DRIVER_ACTIVE_TRIP = """
SELECT t.trip_id, t.status, t.fare, r.passenger_id, u.name AS passenger_name
FROM trip t JOIN ride_request r USING(request_id)
JOIN app_user u ON u.user_id = r.passenger_id
WHERE t.driver_id=%(driver)s AND t.status IN ('assigned','arrived','ongoing')"""

NO_PAYMENT_IDX = ["DROP INDEX IF EXISTS idx_payment_trip"]
WITH_PAYMENT_IDX = ["CREATE INDEX IF NOT EXISTS idx_payment_trip ON payment(trip_id, payment_id)"]

CASES = [
    ("司機行程紀錄", "A  LATERAL，payment 無索引（原始）", DRIVER_LATERAL, NO_PAYMENT_IDX),
    ("司機行程紀錄", "B  改寫為 DISTINCT ON，無索引", DRIVER_DISTINCT_ON, NO_PAYMENT_IDX),
    ("司機行程紀錄", "C  LATERAL ＋ idx_payment_trip", DRIVER_LATERAL, WITH_PAYMENT_IDX),
    ("司機行程紀錄", "D  C 再移除 idx_trip_driver", DRIVER_LATERAL,
     WITH_PAYMENT_IDX + ["DROP INDEX idx_trip_driver"]),
    ("乘客行程紀錄", "A  LATERAL，payment 無索引（原始）", PASSENGER_LATERAL, NO_PAYMENT_IDX),
    ("乘客行程紀錄", "C  LATERAL ＋ idx_payment_trip", PASSENGER_LATERAL, WITH_PAYMENT_IDX),
    ("乘客行程紀錄", "D  C 再移除 idx_request_passenger", PASSENGER_LATERAL,
     WITH_PAYMENT_IDX + ["DROP INDEX idx_request_passenger"]),
    ("司機輪詢目前行程", "有 idx_trip_driver", DRIVER_ACTIVE_TRIP, []),
    ("司機輪詢目前行程", "移除 idx_trip_driver", DRIVER_ACTIVE_TRIP, ["DROP INDEX idx_trip_driver"]),
    ("司機收到的評價", "有 idx_trip_driver", DRIVER_REVIEWS, []),
    ("司機收到的評價", "移除 idx_trip_driver", DRIVER_REVIEWS, ["DROP INDEX idx_trip_driver"]),
]


def execution_ms(conn, sql, params):
    plan = conn.execute("EXPLAIN (ANALYZE, FORMAT JSON) " + sql, params).fetchone()[0]
    return plan[0]["Execution Time"]


def main():
    load_dotenv(ROOT / ".env")
    with psycopg.connect(default_url()) as conn:
        # worst case: the driver and the passenger with the most records
        params = {
            "driver": conn.execute("SELECT driver_id FROM trip GROUP BY 1 ORDER BY count(*) DESC LIMIT 1").fetchone()[0],
            "passenger": conn.execute(
                "SELECT passenger_id FROM ride_request GROUP BY 1 ORDER BY count(*) DESC LIMIT 1").fetchone()[0],
        }
        counts = conn.execute("""SELECT (SELECT count(*) FROM trip WHERE driver_id=%(driver)s) AS driver_trips,
                                        (SELECT count(*) FROM ride_request WHERE passenger_id=%(passenger)s) AS passenger_requests,
                                        (SELECT count(*) FROM payment) AS payments,
                                        (SELECT count(*) FROM trip) AS trips""", params).fetchone()
        conn.rollback()
        print("資料量：司機 %s 趟、乘客 %s 筆請求、payment %s 筆、trip %s 筆" % counts)
        print(f"{'查詢':<10} {'寫法':<36} " + " ".join(f"#{i + 1:>7}" for i in range(RUNS)) + "      平均")
        quick = "--quick" in sys.argv
        for page, label, sql, ddl in CASES:
            if quick and label.startswith("A "):
                continue
            try:
                for statement in ddl:
                    conn.execute(statement)
                conn.execute("ANALYZE payment")
                execution_ms(conn, sql, params)          # warm-up
                times = [execution_ms(conn, sql, params) for _ in range(RUNS)]
            finally:
                conn.rollback()
            print(f"{page:<10} {label:<36} " + " ".join(f"{t:8.2f}" for t in times)
                  + f"  {statistics.mean(times):8.2f}")


if __name__ == "__main__":
    main()
