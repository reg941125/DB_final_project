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


def default_url():
    return os.environ.get("DATABASE_URL", "postgresql://postgres@localhost:5432/ride_hailing")
