from datetime import datetime, timezone

from app.clock import Clock
from app.db import connect, init_db
from seed.generate import seed


def clean_conn():
    conn = connect(":memory:")
    init_db(conn)
    clock = Clock(datetime(2026, 12, 12, 9, 30, tzinfo=timezone.utc))
    seed(conn, clock, "clean")
    return conn, clock