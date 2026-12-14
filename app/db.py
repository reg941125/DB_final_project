import os
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.rows import dict_row
from flask import g, current_app

SCHEMA = Path(__file__).with_name("schema.sql")


def connect(url):
    # autocommit: transactions are controlled explicitly with BEGIN/COMMIT in services.
    return psycopg.connect(url, autocommit=True, row_factory=dict_row)


def get_db():
    if "db" not in g:
        g.db = connect(current_app.config["DATABASE_URL"])
    return g.db


def close_db(_=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def ensure_database(url):
    """Create the target database if it does not exist yet."""
    info = conninfo_to_dict(url)
    name = info["dbname"]
    admin = make_conninfo(url, dbname="postgres")
    with psycopg.connect(admin, autocommit=True) as c:
        if not c.execute("SELECT 1 FROM pg_database WHERE datname=%s", (name,)).fetchone():
            c.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))


def table_exists(url):
    with connect(url) as c:
        return c.execute("SELECT to_regclass('public.app_user') AS t").fetchone()["t"] is not None


def init_db(url):
    """(Re)create all tables from schema.sql. Only drops this project's own tables."""
    ensure_database(url)
    with connect(url) as c:
        c.execute(SCHEMA.read_text(encoding="utf-8"))


def remove_request_payment_type(url):
    """Upgrade cash-only bookings while retaining all existing payment records."""
    with connect(url) as db:
        if db.execute("""
            SELECT 1 FROM pg_attribute
            WHERE attrelid = 'ride_request'::regclass
              AND attname = 'payment_type' AND NOT attisdropped
        """).fetchone():
            db.execute("ALTER TABLE ride_request DROP COLUMN IF EXISTS payment_type")


def migrate_cash_payments(url):
    """Keep a snapshot of the old ledger and move completed cash receipts to the new model."""
    legacy_column = """
        SELECT 1 FROM pg_attribute
        WHERE attrelid = 'payment'::regclass
          AND attname = 'payment_id' AND NOT attisdropped
    """
    with connect(url) as db:
        if db.execute(legacy_column).fetchone() is None:
            return
        with db.transaction():
            db.execute("LOCK TABLE payment IN ACCESS EXCLUSIVE MODE")
            if db.execute(legacy_column).fetchone() is None:
                return
            db.execute("CREATE TABLE payment_legacy AS TABLE payment")
            db.execute("""
                WITH receipts AS (
                    SELECT DISTINCT ON (p.trip_id) p.payment_id
                    FROM payment p JOIN trip t USING (trip_id)
                    WHERE t.status = 'completed' AND p.payment_time IS NOT NULL
                      AND p.payment_type = 'cash' AND p.payment_status = 'succeeded'
                      AND NOT EXISTS (
                          SELECT 1 FROM payment refund
                          WHERE refund.trip_id = p.trip_id AND refund.payment_id > p.payment_id
                            AND refund.payment_type = 'cash' AND refund.payment_status = 'refunded'
                      )
                    ORDER BY p.trip_id, p.payment_id DESC
                )
                DELETE FROM payment p
                WHERE NOT EXISTS (SELECT 1 FROM receipts r WHERE r.payment_id = p.payment_id)
            """)
            db.execute("""
                ALTER TABLE payment
                    DROP CONSTRAINT payment_pkey,
                    DROP COLUMN payment_id,
                    DROP COLUMN payment_type,
                    DROP COLUMN payment_status,
                    ALTER COLUMN payment_time SET NOT NULL,
                    ADD PRIMARY KEY (trip_id)
            """)


def ensure_trip_timeline(url):
    """Upgrade existing databases: trips record when the driver reached the pickup point."""
    with connect(url) as db:
        db.execute("ALTER TABLE trip ADD COLUMN IF NOT EXISTS arrived_at TIMESTAMP(0)")


def ensure_vehicle_selection(url):
    """Upgrade existing databases without rebuilding tables or overwriting selections."""
    with connect(url) as db:
        metadata = db.execute("""
            SELECT to_regclass('idx_vehicle_one_in_use') AS idx,
                   EXISTS (
                       SELECT 1 FROM pg_attribute
                       WHERE attrelid='vehicle'::regclass AND attname='deleted_at' AND NOT attisdropped
                   ) AS has_deleted_at
        """).fetchone()
        with db.transaction():
            if not metadata["has_deleted_at"]:
                db.execute("ALTER TABLE vehicle ADD COLUMN IF NOT EXISTS deleted_at TIMESTAMP(0)")
            if metadata["idx"]:
                return
            db.execute("ALTER TABLE vehicle ADD COLUMN IF NOT EXISTS is_in_use BOOLEAN NOT NULL DEFAULT FALSE")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_vehicle_one_in_use ON vehicle(driver_id) WHERE is_in_use")
            db.execute("""
                UPDATE vehicle SET is_in_use=TRUE
                WHERE license_plate IN (
                    SELECT DISTINCT ON (v.driver_id) v.license_plate
                    FROM vehicle v
                    LEFT JOIN trip t ON t.driver_id=v.driver_id AND t.license_plate=v.license_plate
                                    AND t.status IN ('assigned','arrived','ongoing')
                    WHERE v.deleted_at IS NULL AND NOT EXISTS (
                        SELECT 1 FROM vehicle selected WHERE selected.driver_id=v.driver_id AND selected.is_in_use
                    )
                    ORDER BY v.driver_id, (t.trip_id IS NOT NULL) DESC, v.license_plate
                )
            """)


def default_url():
    return os.environ.get("DATABASE_URL", "postgresql://postgres@localhost:5432/ride_hailing")
