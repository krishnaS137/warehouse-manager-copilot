"""Shared seed helpers: one Ctx plus tiny builders used by both organic generation and demo pins (DRY)."""
import random
import sqlite3
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from app.db import next_id

UTC = timezone.utc
CUTOFFS = ["12:00", "16:00", "20:00"]


def iso(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class Ctx:
    def __init__(self, conn, clock, profile, days, rng_seed):
        self.conn, self.clock, self.profile, self.days = conn, clock, profile, days
        self.demo = profile == "demo"
        self.rng = random.Random(rng_seed)
        self.tz = ZoneInfo("Asia/Kolkata")
        self.now = clock.now()
        self.today = date.fromisoformat(clock.business_date())
        self.batch_seq: dict[str, int] = {}

    def at(self, d: date, hhmm: str) -> datetime:
        h, m = map(int, hhmm.split(":"))
        return datetime(d.year, d.month, d.day, h, m, tzinfo=self.tz)

    def ago(self, **kw) -> datetime:
        return self.now - timedelta(**kw)

    def id(self, prefix: str) -> str:
        return next_id(self.conn, prefix)

    def q(self, sql: str, *params):
        return self.conn.execute(sql, params)

    def rows(self, sql: str, *params) -> list[sqlite3.Row]:
        return self.conn.execute(sql, params).fetchall()


def new_batch(c: Ctx, sku_id: str, received: date, expiry: date | None) -> str:
    key = received.strftime("%y%m%d")
    c.batch_seq[key] = c.batch_seq.get(key, 0) + 1
    batch_id = f"LOT-{key}-{c.batch_seq[key]:02d}"
    c.q("INSERT INTO wms_batch VALUES (?,?,?,?)", batch_id, sku_id, received.isoformat(),
        expiry.isoformat() if expiry else None)
    return batch_id


def make_order(c: Ctx, *, status, cutoff, lines, priority="NORMAL", created, dispatched=None, customer=None) -> str:
    order_id = c.id("SO")
    customer = customer or f"CUS-{c.rng.randint(1, 10):02d}"
    c.q("INSERT INTO erp_order(order_id,customer_id,created_at,cutoff_at,priority,status,dispatched_at) VALUES (?,?,?,?,?,?,?)",
        order_id, customer, iso(created), iso(cutoff) if cutoff else None, priority, status,
        iso(dispatched) if dispatched else None)
    for n, (sku, qty) in enumerate(lines, 1):
        c.q("INSERT INTO erp_order_line VALUES (?,?,?,?)", order_id, n, sku, qty)
    return order_id


def make_appointment(c: Ctx, delivery_id: str, start: datetime, status: str, minutes: int = 60) -> bool:
    """Try the inbound docks in turn. BOOKED slots can clash; returns False if none was free."""
    for dock in ("DOCK-1", "DOCK-2"):
        try:
            c.q("INSERT INTO tms_appointment VALUES (?,?,?,?,?,?,?)", c.id("APT"), delivery_id, dock,
                iso(start), iso(start + timedelta(minutes=minutes)), status, iso(c.now))
            return True
        except sqlite3.IntegrityError:
            continue
    return False


def make_delivery(c: Ctx, supplier_id: str, expected: datetime | None, status: str, *,
                  arrived=None, received=None, lines=None, partial=False, appointment=None,
                  discrepancy_status="RESOLVED") -> str:
    """lines: [(sku, qty)] or None for 1-3 random SKUs of this supplier."""
    if lines is None:
        sup_skus = [r["sku_id"] for r in c.rows("SELECT sku_id FROM wms_sku WHERE primary_supplier_id=?", supplier_id)]
        picked = c.rng.sample(sup_skus, min(len(sup_skus), c.rng.randint(1, 3)))
        lines = [(s, c.rng.randint(5, 40) * 10) for s in picked]
    po_id, dlv_id = c.id("PO"), c.id("DLV")
    base = (expected or c.now).date()
    c.q("INSERT INTO erp_purchase_order VALUES (?,?,?)", po_id, supplier_id, (base - timedelta(days=3)).isoformat())
    done = status in ("RECEIVED", "PARTIAL")
    c.q("INSERT INTO tms_delivery VALUES (?,?,?,?,?,?,?)", dlv_id, po_id, supplier_id,
        iso(expected) if expected else None, status, iso(arrived) if arrived else None,
        iso(received) if received else None)
    for n, (sku, qty) in enumerate(lines, 1):
        perishable = c.q("SELECT is_perishable FROM wms_sku WHERE sku_id=?", sku).fetchone()[0]
        expiry = (base + timedelta(days=c.rng.randint(90, 180))).isoformat() if perishable else None
        got = (int(qty * 0.8) if (partial and n == 1) else qty) if done else None
        c.q("INSERT INTO tms_delivery_line VALUES (?,?,?,?,?,?,NULL)", dlv_id, n, sku, qty, expiry, got)
        if partial and n == 1 and done:
            c.q("INSERT INTO wms_discrepancy VALUES (?,?,?,?,?,?,?,?)", c.id("DSC"), dlv_id, n, "MISSING", qty - got,
                "short delivery", discrepancy_status, iso(received or c.now))
    if appointment:
        make_appointment(c, dlv_id, *appointment)
    return dlv_id