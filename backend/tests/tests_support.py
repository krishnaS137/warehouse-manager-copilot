from datetime import datetime, timezone

from app.clock import Clock
from app.db import connect, init_db
from seed.generate import seed


def make_conn(profile="clean", path=":memory:", hh=9, mm=30):
    conn = connect(path)
    init_db(conn)
    clock = Clock(datetime(2026, 12, 12, hh, mm, tzinfo=timezone.utc))
    seed(conn, clock, profile)
    return conn, clock


def clean_conn():
    return make_conn("clean")


def demo_conn(path=":memory:"):
    return make_conn("demo", path)