"""Append a one-time demo dataset to an initialized PostgreSQL database."""

import random
from datetime import timedelta
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from werkzeug.security import generate_password_hash

from app import PLACES, db
from app.services import estimate_fare


RIDE_COUNT = 10_000
PASSENGER_COUNT = 100
DRIVER_COUNT = 10
DEMO_PASSWORD = "bulk-demo-1234"


def create_user(conn, role, number, password_hash, name, created_at):
    return conn.execute(
        """INSERT INTO app_user(phone_number, email, name, password, created_at)
           VALUES (%s, %s, %s, %s, %s) RETURNING user_id""",
        (f"demo-{role}-{number:03d}", f"bulk-{role}-{number:03d}@example.com",
         name, password_hash, created_at),
    ).fetchone()["user_id"]


def request_rows(passenger_ids, first_request):
    rng = random.Random(42)
    places = tuple(PLACES.values())
    for index in range(RIDE_COUNT):
        pickup, destination = rng.sample(places, 2)
        yield (
            passenger_ids[index % len(passenger_ids)],
            first_request + timedelta(minutes=15 * index),
            *pickup, *destination, estimate_fare(*pickup, *destination),
        )


def seed(url):
    password_hash = generate_password_hash(DEMO_PASSWORD)
    with db.connect(url) as conn, conn.transaction():
        first_request = conn.execute(
            """SELECT LOCALTIMESTAMP(0) - INTERVAL '1 day'
                      - %s * INTERVAL '15 minutes' AS first_request""",
            (RIDE_COUNT - 1,),
        ).fetchone()["first_request"]
        registered_at = first_request - timedelta(days=1)
        passenger_ids = []
        for number in range(1, PASSENGER_COUNT + 1):
            uid = create_user(
                conn, "passenger", number, password_hash, f"展示乘客 {number:03d}", registered_at,
            )
            conn.execute("INSERT INTO passenger(user_id) VALUES (%s)", (uid,))
            passenger_ids.append(uid)

        driver_ids = []
        plates = []
        for number in range(1, DRIVER_COUNT + 1):
            uid = create_user(
                conn, "driver", number, password_hash, f"展示司機 {number:03d}", registered_at,
            )
            plate = f"BULK-{number:03d}"
            conn.execute(
                "INSERT INTO driver(user_id, license_no, status) VALUES (%s, %s, 'offline')",
                (uid, f"BULK-DEMO-{number:03d}"),
            )
            conn.execute(
                """INSERT INTO vehicle(license_plate, driver_id, brand, model, color, is_in_use)
                   VALUES (%s, %s, 'Toyota', 'Altis', '白', TRUE)""",
                (plate, uid),
            )
            driver_ids.append(uid)
            plates.append(plate)

        with conn.cursor() as cursor:
            cursor.executemany(
                """INSERT INTO ride_request (
                       passenger_id, request_time, pickup_latitude, pickup_longitude,
                       destination_latitude, destination_longitude, estimated_fare,
                       status, payment_type
                   ) VALUES (%s, %s, %s, %s, %s, %s, %s, 'matched', 'cash')""",
                request_rows(passenger_ids, first_request),
            )

        conn.execute(
            """WITH numbered_requests AS (
                   SELECT request_id, request_time, estimated_fare,
                          (row_number() OVER (ORDER BY request_time) - 1)::integer AS n
                   FROM ride_request
                   WHERE passenger_id = ANY(%s)
               ), demo_drivers AS (
                   SELECT driver_id, plate, position
                   FROM unnest(%s::integer[], %s::text[]) WITH ORDINALITY
                        AS d(driver_id, plate, position)
               ), completed AS (
                   INSERT INTO trip(request_id, driver_id, license_plate, start_time, end_time, fare, status)
                   SELECT r.request_id, d.driver_id, d.plate,
                          r.request_time + INTERVAL '5 minutes',
                          r.request_time + (17 + mod(r.n, 16)) * INTERVAL '1 minute',
                          r.estimated_fare, 'completed'
                   FROM numbered_requests r
                   JOIN demo_drivers d ON d.position = 1 + mod(r.n, %s)
                   RETURNING trip_id, end_time, fare
               ), paid AS (
                   INSERT INTO payment(trip_id, payment_time, amount, payment_status, payment_type)
                   SELECT trip_id, end_time, fare, 'succeeded', 'cash' FROM completed
               )
               INSERT INTO rating(trip_id, type, score, comment, created_at)
               SELECT trip_id, 'passenger', 4 + mod(trip_id, 2), '上車順利，乘坐舒適。',
                      end_time + INTERVAL '10 minutes' FROM completed
               UNION ALL
               SELECT trip_id, 'driver', 4 + mod(trip_id + 1, 2), '乘客準時到達上車地點。',
                      end_time + INTERVAL '15 minutes' FROM completed""",
            (passenger_ids, driver_ids, plates, DRIVER_COUNT),
        )


def main():
    load_dotenv(Path(__file__).with_name(".env"))
    try:
        seed(db.default_url())
    except psycopg.errors.UniqueViolation:
        raise SystemExit("展示帳號、駕照或車牌已存在，這次沒有寫入任何展示資料。") from None
    except psycopg.errors.UndefinedTable:
        raise SystemExit("請先啟動專案，讓 PostgreSQL 建好資料表後再執行。") from None
    print(f"已新增 {RIDE_COUNT:,} 筆完單、{PASSENGER_COUNT} 個乘客及 {DRIVER_COUNT} 個司機。")
    print(f"乘客登入：bulk-passenger-001@example.com / {DEMO_PASSWORD}")


if __name__ == "__main__":
    main()
