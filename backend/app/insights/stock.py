from datetime import date
from typing import Literal

from pydantic import BaseModel

from app.insights.base import envelope, insight, rows, setting, suggestion


class Ins04Args(BaseModel):
    sku_id: str | None = None
    bin_id: str | None = None
    focus: Literal["both", "skus", "pick_bins"] = "both"


@insight("INS-04", "SKUs out of stock or below minimum, and picking bins below their minimum, with available quantities", Ins04Args)
def low_stock(conn, clock, a):
    items, missing, suggestions = [], [], []
    if a.focus in ("both", "skus"):
        for r in rows(conn, "SELECT * FROM v_sku_stock WHERE is_low=1 AND (? IS NULL OR sku_id=?) ORDER BY available", a.sku_id, a.sku_id):
            out = r["available"] <= 0
            short = None if r["min_level"] is None else r["min_level"] - r["available"]
            items.append({"kind": "SKU", "status": "OUT_OF_STOCK" if out else "BELOW_MINIMUM", "shortfall": short, **r})
        for r in rows(conn, "SELECT sku_id, name FROM wms_sku WHERE min_level IS NULL AND (? IS NULL OR sku_id=?)", a.sku_id, a.sku_id):
            missing.append(f"{r['name']} has no minimum level: only the stock-out check applies")
    if a.focus in ("both", "pick_bins"):
        for r in rows(conn, """
            SELECT p.bin_id, p.sku_id, k.name AS sku_name, p.capacity_units, p.min_units, p.usable_qty, p.usable_reserve_qty,
                   COALESCE((SELECT SUM(qty) FROM v_commitment WHERE to_loc=p.bin_id),0) AS incoming,
                   COALESCE((SELECT SUM(qty) FROM v_commitment m WHERE m.sku_id=p.sku_id AND m.from_loc IN
                             (SELECT bin_id FROM wms_bin WHERE zone_code LIKE 'RSV-%')),0) AS reserve_outgoing
            FROM v_pick_bin_status p JOIN wms_sku k ON k.sku_id=p.sku_id
            WHERE p.usable_qty < p.min_units AND (? IS NULL OR p.bin_id=?) AND (? IS NULL OR p.sku_id=?)
            ORDER BY 1.0*p.usable_qty/p.min_units""", a.bin_id, a.bin_id, a.sku_id, a.sku_id):
            free_reserve = max(r["usable_reserve_qty"] - r["reserve_outgoing"], 0)
            room = r["capacity_units"] - r["usable_qty"] - r["incoming"]
            suggested = max(min(room, free_reserve), 0)
            items.append({"kind": "PICK_BIN", "status": "EMPTY" if r["usable_qty"] == 0 else "LOW", "free_reserve_qty": free_reserve,
                          "suggested_replenish_qty": suggested, "open_replenishment_qty": r["incoming"],
                          "needs_replenishment": suggested > 0 and r["incoming"] == 0, **r})
            if suggested > 0 and r["incoming"] == 0:
                suggestions.append(suggestion("ACT-16", f"Bin {r['bin_id']} ({r['sku_name']}) has {r['usable_qty']} of minimum {r['min_units']}; "
                                              f"reserve can supply {suggested}", bin_id=r["bin_id"], sku_id=r["sku_id"], qty=suggested))
    return envelope("INS-04", clock, items=items, missing=missing, suggestions=suggestions,
                    metrics={"skus_low": sum(i["kind"] == "SKU" for i in items), "pick_bins_low": sum(i["kind"] == "PICK_BIN" for i in items)},
                    rule="usable = on-hand minus expired, quarantined, damaged, returns and held stock; available = usable minus open order "
                         "quantities. A SKU is low when available <= 0 or below its minimum. A picking bin is low when its usable units are "
                         "below the bin minimum. Open replenishment tasks are shown, and no new one is suggested for that bin.")


class Ins05Args(BaseModel):
    zone_code: str | None = None


@insight("INS-05", "Storage zones that are nearly full: occupied versus total bin capacity", Ins05Args)
def zones_near_full(conn, clock, a):
    threshold = setting(conn, "near_full_pct")
    zones = rows(conn, "SELECT * FROM v_zone_fill ORDER BY zone_code")
    for z in zones:
        z["fill_pct"] = round(100 * z["units"] / z["capacity_units"], 1)
        z["near_full"] = 100 * z["units"] >= threshold * z["capacity_units"]
    counted = [z for z in zones if z["counts_in_fullness"]]
    items = [z for z in counted if (z["zone_code"] == a.zone_code if a.zone_code else z["near_full"])]
    held = [z for z in zones if not z["counts_in_fullness"]]
    suggestions = [suggestion("ACT-20", f"{z['zone_code']} is {z['fill_pct']}% full ({z['units']}/{z['capacity_units']} units): "
                              "move stock to a less full zone or to WH-02", zone_code=z["zone_code"]) for z in items if z["near_full"]]
    return envelope("INS-05", clock, items=items, suggestions=suggestions,
                    metrics={"threshold_pct": threshold, "all_zones": counted, "held_zones": held},
                    rule=f"Fullness = units stored / total bin capacity over picking and reserve zones; near full at {threshold}% or more. "
                         "Quarantine, damaged, returns, hold and staging zones are reported separately and are not counted as fullness.")


class Ins06Args(BaseModel):
    sku_id: str | None = None
    bin_id: str | None = None


@insight("INS-06", "Expired, near-expiry, ageing and slow-moving stock, with age or expiry date", Ins06Args)
def stock_ageing(conn, clock, a):
    today = date.fromisoformat(clock.business_date())
    age_days, slow_days, near_days = setting(conn, "ageing_days"), setting(conn, "slow_days"), setting(conn, "near_expiry_days")
    slow_before = clock.plus(days=-slow_days)
    last_pick = {r["sku_id"]: r["last_pick"] for r in rows(conn, "SELECT sku_id, MAX(picked_at) AS last_pick FROM wms_pick_line GROUP BY sku_id")}
    items, missing = [], []
    for r in rows(conn, """SELECT d.batch_id, d.sku_id, k.name AS sku_name, k.is_perishable, d.bin_id, d.zone_code, d.qty, d.received_date,
                                  d.expiry_date, d.stock_status FROM v_stock_detail d JOIN wms_sku k USING(sku_id)
                           WHERE d.stock_status IN ('AVAILABLE','EXPIRED') AND (? IS NULL OR d.sku_id=?) AND (? IS NULL OR d.bin_id=?)""",
                   a.sku_id, a.sku_id, a.bin_id, a.bin_id):
        flags = []
        left = (date.fromisoformat(r["expiry_date"]) - today).days if r["expiry_date"] else None
        age = (today - date.fromisoformat(r["received_date"])).days if r["received_date"] else None
        if r["stock_status"] == "EXPIRED":
            flags.append("EXPIRED")
        elif left is not None and left <= near_days:
            flags.append("NEAR_EXPIRY")
        if age is not None and age > age_days:
            flags.append("AGEING")
        if (last_pick.get(r["sku_id"]) or "") < slow_before:
            flags.append("SLOW_MOVING")
        if r["is_perishable"] and r["expiry_date"] is None:
            missing.append(f"Batch {r['batch_id']} is perishable but has no expiry date")
        if r["received_date"] is None:
            missing.append(f"Batch {r['batch_id']} has no receipt date: age not assessed")
        if flags:
            items.append({**r, "flags": flags, "age_days": age, "days_to_expiry": left, "last_pick_local": clock.local(last_pick.get(r["sku_id"]))})
    rank = {"EXPIRED": 0, "NEAR_EXPIRY": 1, "AGEING": 2, "SLOW_MOVING": 3}
    items.sort(key=lambda i: (rank[i["flags"][0]], i["days_to_expiry"] if i["days_to_expiry"] is not None else 9999, i["batch_id"]))
    suggestions = [suggestion("ACT-19", f"{i['sku_name']} batch {i['batch_id']} expired {-i['days_to_expiry']} day(s) ago in {i['bin_id']}: "
                              "request disposal", batch_id=i["batch_id"], bin_id=i["bin_id"], qty=i["qty"])
                   for i in items if "EXPIRED" in i["flags"]]
    metrics = {f: sum(f in i["flags"] for i in items) for f in rank}
    return envelope("INS-06", clock, items=items, missing=missing, suggestions=suggestions, metrics=metrics,
                    rule=f"Expired = expiry date before today (valid through the expiry date). Near expiry = expires within {near_days} days. "
                         f"Ageing = received more than {age_days} days ago. Slow-moving = stock on hand with no pick in {slow_days} days. "
                         "Only sellable (picking and reserve) stock is assessed.")


class Ins07Args(BaseModel):
    days: int = 14
    sku_id: str | None = None
    bin_id: str | None = None


@insight("INS-07", "SKUs with stock-count discrepancies: expected versus counted quantity", Ins07Args)
def count_discrepancies(conn, clock, a):
    recount_pct = setting(conn, "recount_pct")
    since = clock.plus(days=-a.days)
    items, suggestions = [], []
    for r in rows(conn, """
        SELECT c.cnt_id, c.bin_id, c.sku_id, k.name AS sku_name, c.expected_qty, c.counted_qty, c.completed_at, s.full_name AS counted_by,
               (SELECT adj_id FROM wms_adjustment_request w WHERE w.cnt_id=c.cnt_id AND w.status='PENDING') AS open_adjustment
        FROM wms_count c JOIN wms_sku k USING(sku_id) LEFT JOIN hr_staff s ON s.staff_id=c.counted_by
        WHERE c.status='COMPLETED' AND c.completed_at>=? AND c.counted_qty<>c.expected_qty
          AND c.completed_at=(SELECT MAX(x.completed_at) FROM wms_count x WHERE x.bin_id=c.bin_id AND x.status='COMPLETED')
          AND (? IS NULL OR c.sku_id=?) AND (? IS NULL OR c.bin_id=?)
        ORDER BY c.completed_at DESC""", since, a.sku_id, a.sku_id, a.bin_id, a.bin_id):
        diff = r["counted_qty"] - r["expected_qty"]
        pct = round(100 * diff / r["expected_qty"], 1) if r["expected_qty"] else None
        recount = pct is not None and abs(pct) >= recount_pct
        items.append({**r, "difference": diff, "difference_pct": pct, "completed_local": clock.local(r["completed_at"]), "recount_first": recount})
        if r["open_adjustment"]:
            continue
        if recount:
            suggestions.append(suggestion("ACT-17", f"{r['sku_name']} in {r['bin_id']} is off by {abs(pct)}%: recount before adjusting", bin_id=r["bin_id"]))
        else:
            suggestions.append(suggestion("ACT-18", f"{r['sku_name']} in {r['bin_id']} is off by {diff}: raise an adjustment request", cnt_id=r["cnt_id"]))
    planned = conn.execute("SELECT COUNT(*) FROM wms_count WHERE status='PLANNED'").fetchone()[0]
    return envelope("INS-07", clock, items=items, suggestions=suggestions, metrics={"planned_counts_excluded": planned}, period=f"last {a.days} days",
                    rule=f"Latest completed count per bin; any difference between counted and expected is a discrepancy. A difference of "
                         f"{recount_pct}% or more suggests a recount first. Earlier counts superseded by a later match, and planned counts, are excluded.")