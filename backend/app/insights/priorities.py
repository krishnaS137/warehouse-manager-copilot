from app.insights.base import REGISTRY, envelope, insight, rows

SOURCES = ("INS-01", "INS-03", "INS-04", "INS-05", "INS-06", "INS-07", "INS-09")


@insight("INS-10", "What to address first today: overdue work and operational risks, ranked")
def priorities(conn, clock, a):
    src = {code: REGISTRY[code].fn(conn, clock, REGISTRY[code].args()) for code in SOURCES}
    found = []  # (tier, category, title, evidence, source)

    def add(tier, category, title, evidence, source):
        found.append((tier, category, title, evidence, source))

    for t in rows(conn, "SELECT * FROM task_ticket WHERE status IN ('OPEN','IN_PROGRESS','ESCALATED')"):
        urgent = t["severity"] in ("CRITICAL", "HIGH")
        add(1 if urgent else 9, f"{t['ticket_type'].title()} ticket", f"{t['severity']} {t['ticket_type'].lower()} ticket: {t['description']}",
            f"{t['target_kind'].title()} {t['target_id']}, open since {clock.local(t['created_at'])}", "task desk")
    for o in src["INS-03"]["items"]:
        past = any(r["code"] == "PAST_CUTOFF" for r in o["reasons"])
        add(2 if past else 4, "Order at risk", f"Order {o['order_id']} ({o['customer']}, {o['priority']}) is at risk",
            "; ".join(r["detail"] for r in o["reasons"]), "INS-03")
    for i in src["INS-06"]["items"]:
        if "EXPIRED" in i["flags"]:
            add(3, "Expired stock", f"{i['qty']} units of {i['sku_name']} expired in {i['bin_id']}", f"batch {i['batch_id']}, expired {i['expiry_date']}", "INS-06")
    for d in src["INS-01"]["items"]:
        if d["class"] == "OVERDUE":
            add(5, "Overdue delivery", f"Delivery from {d['supplier']} is {d['minutes_late']} min late", f"expected {d['expected_local']}", "INS-01")
        elif d["class"] == "ARRIVED_WAITING" and not d["has_task"]:
            add(7, "Delivery waiting", f"Delivery from {d['supplier']} has arrived with no unloading task", f"arrived {clock.local(d['arrived_at'])}", "INS-01")
    for s in src["INS-09"]["items"]:
        if "UNDERSTAFFED" in s["flags"]:
            add(6, "Understaffed shift", f"{s['shift']} shift is understaffed",
                ", ".join(f"{k['skill']} {k['available']}/{k['minimum']}" for k in s["skill_shortfalls"]), "INS-09")
        elif "OVERLOADED" in s["flags"]:
            add(12, "Overloaded shift", f"{s['shift']} shift is at {s['utilisation_pct']}% utilisation", f"{s['workload_hours']} h of work for {s['capacity_hours']} h", "INS-09")
    for t in rows(conn, """SELECT t.task_id, t.title, t.due_at, t.priority, s.full_name AS owner FROM task_task t JOIN hr_staff s ON s.staff_id=t.owner_id
                           WHERE t.status IN ('OPEN','IN_PROGRESS','BLOCKED') AND t.due_at<? ORDER BY t.due_at""", clock.now_iso()):
        add(7, "Overdue task", f"Overdue: {t['title']} ({t['owner']})", f"was due {clock.local(t['due_at'])}", "task desk")
    for i in src["INS-04"]["items"]:
        if i["kind"] == "SKU" and i["status"] == "OUT_OF_STOCK":
            add(8, "Out of stock", f"{i['name']} is out of stock", f"available {i['available']}, quarantined {i['quarantined']}", "INS-04")
        elif i["kind"] == "PICK_BIN" and i["needs_replenishment"]:
            add(9, "Low picking bin", f"Picking bin {i['bin_id']} ({i['sku_name']}) is low", f"{i['usable_qty']} of minimum {i['min_units']}; reserve has {i['free_reserve_qty']}", "INS-04")
    for i in src["INS-07"]["items"]:
        if i["recount_first"]:
            add(10, "Count discrepancy", f"{i['sku_name']} in {i['bin_id']} is off by {i['difference_pct']}%", f"expected {i['expected_qty']}, counted {i['counted_qty']}", "INS-07")
    for z in src["INS-05"]["items"]:
        add(11, "Zone nearly full", f"{z['zone_code']} is {z['fill_pct']}% full", f"{z['units']} of {z['capacity_units']} units", "INS-05")
    found.sort(key=lambda f: f[0])  # stable: keeps each source's own order within a tier
    items = [{"rank": n, "category": f[1], "title": f[2], "evidence": f[3], "source": f[4]} for n, f in enumerate(found[:10], 1)]
    missing = [m for code in SOURCES for m in src[code]["missing"] if "workload" not in m][:5]
    order = ("INS-03", "INS-06", "INS-01", "INS-09", "INS-04", "INS-07", "INS-05")
    suggestions = [s for code in order for s in src[code]["suggestions"]]
    return envelope("INS-10", clock, items=items, missing=missing, suggestions=suggestions, metrics={"total_candidates": len(found)},
                    rule="Ranked by fixed tiers: safety tickets, orders past cutoff, expired stock, orders near cutoff, overdue deliveries, understaffed shifts, "
                         "overdue tasks, stock-outs, low picking bins, large count differences, nearly full zones, overloaded shifts. Every item comes from "
                         "the other insights or the task desk.")