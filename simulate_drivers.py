"""Move dedicated demo drivers around Taipei and publish their latest positions."""

import argparse
import math
import random
import secrets
import time
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from redis.exceptions import RedisError
from werkzeug.security import generate_password_hash

from app import db
from app.locations import DriverLocations
from app.services import haversine_km


# Approximate loops near NTU and Taipei 101. Drivers interpolate between waypoints.
ROUTES = (
    ((25.0173, 121.5398), (25.0167, 121.5339), (25.0209, 121.5320),
     (25.0264, 121.5345), (25.0240, 121.5420), (25.0197, 121.5423)),
    ((25.0340, 121.5645), (25.0331, 121.5577), (25.0404, 121.5579),
     (25.0401, 121.5687), (25.0329, 121.5689)),
)


def create_simulation_drivers(conn, count):
    password = generate_password_hash(secrets.token_urlsafe(32))
    driver_ids = []
    with conn.transaction():
        for number in range(1, count + 1):
            email = f"sim-driver-{number:04d}@example.invalid"
            plate = f"SIMGPS-{number:04d}"
            conn.execute(
                """INSERT INTO app_user(phone_number, email, name, password)
                   VALUES (%s, %s, %s, %s) ON CONFLICT(email) DO NOTHING""",
                (plate, email, f"模擬司機 {number:04d}", password),
            )
            driver_id = conn.execute(
                "SELECT user_id FROM app_user WHERE email=%s", (email,)
            ).fetchone()["user_id"]
            conn.execute(
                "INSERT INTO driver(user_id, license_no) VALUES (%s, %s) ON CONFLICT(user_id) DO NOTHING",
                (driver_id, plate),
            )
            conn.execute(
                """INSERT INTO vehicle(license_plate, driver_id, brand, model, color, is_in_use)
                   VALUES (%s, %s, 'Toyota', 'Altis', '白', TRUE)
                   ON CONFLICT(license_plate) DO NOTHING""",
                (plate, driver_id),
            )
            driver_ids.append(driver_id)
    return driver_ids


def position_at(segments, distance_km):
    remaining = distance_km % sum(distance for _, _, distance in segments)
    for (lat, lng), (next_lat, next_lng), distance in segments:
        if remaining < distance:
            fraction = remaining / distance
            return lat + fraction * (next_lat - lat), lng + fraction * (next_lng - lng)
        remaining -= distance
    return segments[0][0]


def simulate(conn, locations, driver_ids, duration, interval):
    routes = [[(start, end, haversine_km(*start, *end))
               for start, end in zip(points, points[1:] + points[:1])] for points in ROUTES]
    rng = random.Random()
    drivers = []
    for index, driver_id in enumerate(driver_ids):
        route = routes[index % len(routes)]
        length_km = sum(distance for _, _, distance in route)
        drivers.append((driver_id, route, rng.uniform(0, length_km), rng.uniform(20, 45)))

    started = time.monotonic()
    deadline = started + duration
    elapsed = 0.0
    tick = 0
    try:
        while elapsed < duration:
            for driver_id, route, offset, speed_kmh in drivers:
                point = position_at(route, offset + speed_kmh * elapsed / 3600)
                locations.set(driver_id, *point)
            if tick == 0:
                conn.execute(
                    "UPDATE driver SET status='available' WHERE user_id=ANY(%s) AND status='offline'",
                    (driver_ids,),
                )
            tick += 1
            print(f"{elapsed:6.1f}s 已更新 {len(drivers)} 位司機，第 {tick} 批", flush=True)
            next_update = min(started + tick * interval, deadline)
            time.sleep(max(0, next_update - time.monotonic()))
            elapsed = time.monotonic() - started
    finally:
        conn.execute(
            "UPDATE driver SET status='offline' WHERE user_id=ANY(%s) AND status='available'",
            (driver_ids,),
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--drivers", type=int, default=20, help="司機人數，預設 20")
    parser.add_argument("--duration", type=float, default=120, help="模擬秒數，預設 120")
    parser.add_argument("--interval", type=float, default=5, help="座標更新間隔秒數，預設 5")
    args = parser.parse_args()
    if args.drivers < 1:
        parser.error("--drivers 必須大於 0")
    for option in ("duration", "interval"):
        value = getattr(args, option)
        if not math.isfinite(value) or value <= 0:
            parser.error(f"--{option} 必須是大於 0 的有限數值")

    load_dotenv(Path(__file__).with_name(".env"))
    url = db.default_url()
    try:
        locations = DriverLocations.from_environment(url)
        with locations.client as client:
            if args.interval >= locations.ttl_seconds:
                parser.error("--interval 必須小於 DRIVER_LOCATION_TTL_SECONDS")
            client.ping()
            with db.connect(url) as conn:
                locked = conn.execute(
                    "SELECT pg_try_advisory_lock(hashtext('ride_hailing.driver_simulator')) AS locked"
                ).fetchone()["locked"]
                if not locked:
                    raise SystemExit("這個資料庫已有司機模擬在執行。")
                driver_ids = create_simulation_drivers(conn, args.drivers)
                simulate(conn, locations, driver_ids, args.duration, args.interval)
    except KeyboardInterrupt:
        print("已停止模擬。")
    except RedisError:
        raise SystemExit("Redis 無法使用，請確認 Redis 服務和 REDIS_URL。") from None
    except psycopg.errors.UndefinedTable:
        raise SystemExit("請先執行 python run.py，建立專案資料表。") from None
    except psycopg.OperationalError:
        raise SystemExit("PostgreSQL 無法使用，請確認服務和 DATABASE_URL。") from None
    except ValueError as error:
        raise SystemExit(str(error)) from None


if __name__ == "__main__":
    main()
