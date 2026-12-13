from pydantic import BaseModel

from app.insights.base import envelope, insight, rows, setting, suggestion

RANK = {"URGENT": 0, "HIGH": 1, "NORMAL": 2, "LOW": 3}
EARLY = ("OPEN", "PICKING", "PICKED", "PACKING")  # not yet PACKED


class Ins03Args(BaseModel):
    horizon_hours: int | None = None  # default: order_risk_hours setting (4)


def picker_windows(conn, clock, first_day: str, last_day: str) -> list[tuple[str, str]]:
    """UTC windows of shifts that have at least one rostered picker."""
    found = rows(conn, """SELECT r.work_date, h.start_time, h.end_time FROM hr_roster r JOIN hr_shift h USING(shift_code)
                          JOIN hr_staff_skill k ON k.staff_id=r.staff_id AND k.skill='PICKING'
                          WHERE r.status='ON_SHIFT' AND r.work_date BETWEEN ? AND ? GROUP BY r.work_date, r.shift_code""",
                 first_day, last_day)
    return [(clock.local_to_iso(r["work_date"], r["start_time"]), clock.local_to_iso(r["work_date"], r["end_time"])) for r in found]


@insight("INS-03", "Outbound orders at risk of missing their dispatch cutoff, with reasons", Ins03Args)
def orders_at_risk(conn, clock, a):
    now = clock.now_iso()
    hours = a.horizon_hours or setting(conn, "order_risk_hours")
    limit = clock.plus(hours=hours)
    orders = rows(conn, """
        SELECT o.order_id, o.priority, o.status, o.cutoff_at, c.name AS customer,
               EXISTS(SELECT 1 FROM tms_dispatch_slot s WHERE s.order_id=o.order_id AND s.status='BOOKED') AS has_slot,
               EXISTS(SELECT 1 FROM task_task t WHERE t.task_type='PICK' AND t.target_key=o.order_id
                      AND t.status IN ('OPEN','IN_PROGRESS','BLOCKED')) AS has_pick_task
        FROM erp_order o JOIN erp_customer c USING(customer_id) WHERE o.status NOT IN ('DISPATCHED','CANCELLED')""")
    lines: dict[str, list] = {}
    for r in rows(conn, "SELECT l.order_id, l.line_no, l.sku_id, k.name, l.qty FROM erp_order_line l JOIN wms_sku k USING(sku_id) ORDER BY 1,2"):
        lines.setdefault(r["order_id"], []).append(r)
    stock = {r["sku_id"]: r["usable"] for r in rows(conn, "SELECT sku_id, usable FROM v_sku_stock")}

    # Competing demand: share each SKU's usable stock across open orders by priority, then cutoff (unknown last), then id.
    # A planning snapshot only: it reserves nothing and never subtracts an order's own quantity from itself.
    shortage: dict[str, list] = {}
    for o in sorted(orders, key=lambda o: (RANK[o["priority"]], o["cutoff_at"] is None, o["cutoff_at"] or "", o["order_id"])):
        for ln in lines.get(o["order_id"], []):
            got = min(ln["qty"], max(stock.get(ln["sku_id"], 0), 0))
            stock[ln["sku_id"]] = stock.get(ln["sku_id"], 0) - got
            if got < ln["qty"]:
                shortage.setdefault(o["order_id"], []).append(
                    {"sku_id": ln["sku_id"], "name": ln["name"], "ordered": ln["qty"], "covered": got, "short_by": ln["qty"] - got})

    first_day, last_day = clock.business_date(), clock.local(limit)[:10]
    windows = picker_windows(conn, clock, first_day, last_day)
    items, missing, by_reason = [], [], {}
    for o in orders:
        cutoff, reasons = o["cutoff_at"], []
        if cutoff is None:
            missing.append(f"{o['order_id']} has no dispatch cutoff: deadline risk not assessed")
        else:
            soon = now <= cutoff <= limit
            if cutoff < now:
                reasons.append(("PAST_CUTOFF", f"cutoff {clock.local(cutoff)} has passed and the order is {o['status']}"))
            if soon and o["status"] in EARLY:
                reasons.append(("NEAR_CUTOFF_NOT_PACKED", f"cutoff {clock.local(cutoff)} is within {hours} h and the order is {o['status']}"))
            if soon and not o["has_slot"]:
                reasons.append(("NO_DISPATCH_SLOT", f"cutoff {clock.local(cutoff)} is within {hours} h and no dock slot is booked"))
            if soon and o["status"] in ("OPEN", "PICKING") and not any(s < cutoff and e > now for s, e in windows):
                reasons.append(("NO_STAFF_LEFT", "no rostered picker is on shift before the cutoff"))
        if o["order_id"] in shortage:
            short = shortage[o["order_id"]]
            reasons.append(("SHORT_STOCK", "; ".join(f"{s['name']}: needs {s['ordered']}, only {s['covered']} usable" for s in short)))
        if reasons:
            for code, _ in reasons:
                by_reason[code] = by_reason.get(code, 0) + 1
            items.append({**o, "cutoff_local": clock.local(cutoff), "reasons": [{"code": c, "detail": d} for c, d in reasons],
                          "short_lines": shortage.get(o["order_id"], [])})
    items.sort(key=lambda i: (RANK[i["priority"]], i["cutoff_at"] is None, i["cutoff_at"] or "", i["order_id"]))

    suggestions = []
    for i in items:
        timing = any(r["code"] in ("PAST_CUTOFF", "NEAR_CUTOFF_NOT_PACKED", "NO_DISPATCH_SLOT", "NO_STAFF_LEFT") for r in i["reasons"])
        if i["status"] == "OPEN" and not i["has_pick_task"] and timing:
            suggestions.append(suggestion("ACT-21", f"Order {i['order_id']} has no picking task and is at risk", order_id=i["order_id"]))
        elif timing and not i["has_slot"] and i["status"] in ("PICKED", "PACKING", "PACKED"):
            suggestions.append(suggestion("ACT-24", f"Order {i['order_id']} needs a dispatch slot", order_id=i["order_id"]))
        elif timing and i["priority"] in ("LOW", "NORMAL"):
            suggestions.append(suggestion("ACT-22", f"Raise priority of order {i['order_id']}", order_id=i["order_id"]))
    return envelope("INS-03", clock, items=items, metrics={"open_orders": len(orders), "at_risk": len(items), **by_reason},
                    missing=missing, suggestions=suggestions,
                    rule=f"At risk if: cutoff passed; cutoff within {hours} h and not yet PACKED; within {hours} h with no booked dock slot; "
                         "within the window with no rostered picker; or usable stock cannot cover its lines. Stock is shared across open orders "
                         "by priority, then earliest cutoff.")