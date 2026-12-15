import pytest

from app.clock import Clock
from app.db import apply_clock, connect, init_db


@pytest.fixture
def clock():
    from datetime import datetime, timezone
    return Clock(datetime(2026, 12, 12, 9, 30, tzinfo=timezone.utc))  # 15:00 IST


@pytest.fixture
def conn(clock):
    c = connect(":memory:")
    init_db(c)
    apply_clock(c, clock)
    yield c
    c.close()