"""PostgreSQL regression test for concurrent acceptance and going offline."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from threading import Event
from time import monotonic, sleep
import unittest
from unittest.mock import patch
from uuid import uuid4

from psycopg import sql

from app import db as dbm, services as svc


class DriverStatusTests(unittest.TestCase):
    def test_acceptance_prevents_concurrent_offline(self):
        url = dbm.default_url()
        schema = sql.Identifier(f"driver_status_test_{uuid4().hex}")
        with ExitStack() as stack:
            admin = stack.enter_context(dbm.connect(url))
            admin.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
            stack.callback(admin.execute, sql.SQL("DROP SCHEMA {} CASCADE").format(schema))

            def connect():
                conn = stack.enter_context(dbm.connect(url))
                conn.execute(sql.SQL("SET search_path TO {}").format(schema))
                conn.execute("SET statement_timeout TO '10s'")
                return conn

            setup = connect()
            setup.execute(dbm.SCHEMA.read_text(encoding="utf-8"))
            passenger, driver = [
                row["user_id"] for row in setup.execute(
                    "INSERT INTO app_user(phone_number, name, password) "
                    "VALUES ('1', 'Passenger', 'unused'), ('2', 'Driver', 'unused') RETURNING user_id"
                )
            ]
            setup.execute("INSERT INTO passenger VALUES (%s)", (passenger,))
            setup.execute("INSERT INTO driver VALUES (%s, 'TEST', 'available')", (driver,))
            svc.add_vehicle(setup, driver, "TEST-123", "Test", "Test", "白色")
            request_id = setup.execute(
                "INSERT INTO ride_request(passenger_id, pickup_latitude, pickup_longitude, "
                "destination_latitude, destination_longitude, estimated_fare) "
                "VALUES (%s, 25, 121, 25, 121, 70) RETURNING request_id", (passenger,)
            ).fetchone()["request_id"]
            setup.execute(
                "INSERT INTO dispatch_notification(request_id, driver_id) VALUES (%s, %s)",
                (request_id, driver),
            )

            accepting = connect()
            switching = connect()
            ready = Event()
            commit = Event()
            record = svc.analytics.record

            def pause_before_commit(*args, **kwargs):
                result = record(*args, **kwargs)
                ready.set()
                if not commit.wait(10):
                    raise TimeoutError("Acceptance did not get permission to commit")
                return result

            with patch.object(svc.analytics, "record", side_effect=pause_before_commit):
                with ThreadPoolExecutor(max_workers=2) as executor:
                    trip = executor.submit(svc.respond, accepting, None, driver, request_id, True)
                    try:
                        self.assertTrue(ready.wait(5), "Acceptance did not reach commit")
                        offline = executor.submit(svc.set_driver_status, switching, None, driver, "offline")
                        deadline = monotonic() + 5
                        while monotonic() < deadline:
                            blockers = admin.execute(
                                "SELECT pg_blocking_pids(%s) AS pids", (switching.info.backend_pid,)
                            ).fetchone()["pids"]
                            if accepting.info.backend_pid in blockers:
                                break
                            sleep(0.01)
                        else:
                            self.fail("Going offline did not wait for acceptance")
                    finally:
                        commit.set()
                    trip_id = trip.result(timeout=5)
                    with self.assertRaisesRegex(svc.ServiceError, "無法切換上下線"):
                        offline.result(timeout=5)

            status = setup.execute(
                "SELECT driver.status AS driver_status, trip.status AS trip_status "
                "FROM trip JOIN driver ON trip.driver_id = driver.user_id WHERE trip_id = %s",
                (trip_id,),
            ).fetchone()
            self.assertEqual(status, {"driver_status": "busy", "trip_status": "assigned"})


if __name__ == "__main__":
    unittest.main()
