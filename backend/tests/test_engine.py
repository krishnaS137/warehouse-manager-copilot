"""ACT-16 and the approval engine, with no model involved (UJ-01, 04, 09, 10, 11, 12)."""
import json

import pytest

from app.actions import Conflict, Invalid, NeedsInput
from app.db import apply_clock
from app import engine
from tests_support import demo_conn

CONV, CORR = "CNV-1", "COR-test"


@pytest.fixture
def env():
    conn, clock = demo_conn()
    conn.execute("INSERT INTO sys_conversation VALUES (?,?)", (CONV, clock.now_iso()))
    apply_clock(conn, clock)
    return conn, clock


def prepare(env, **inputs):
    conn, clock = env
    return engine.create_preview(conn, clock, CONV, CORR, "ACT-16", inputs)


def counts(conn):
    q = lambda t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
    return {t: q(t) for t in ("task_task", "task_line", "task_outbox", "task_history", "wms_movement")} | {
        "stock": conn.execute("SELECT SUM(qty) FROM wms_stock").fetchone()[0]}


def operators(env):
    from app.actions.replenish import operators
    return [o["staff_id"] for o in operators(*env)]


def test_preview_shows_everything_and_is_pending(env):
    conn, clock = env
    before = counts(conn)
    card = prepare(env, sku_id="SKU-1008", owner_id=operators(env)[0])
    labels = dict(card["lines"])
    assert card["status"] == "PENDING" and card["action_code"] == "ACT-16" and len(card["content_hash"]) == 64
    assert labels["To"].startswith("PCK-A-08") and labels["From"].endswith("(reserve)") and "units" in labels["Quantity"]
    assert counts(conn) == before  # a preview writes no business row


def test_missing_items_are_proposed_and_asked_in_one_question(env):
    conn, clock = env
    with pytest.raises(NeedsInput) as e:
        prepare(env)
    assert set(e.value.data["missing"]) == {"pick_bin_id", "owner_id"}
    assert {c["bin_id"] for c in e.value.data["missing"]["pick_bin_id"]} >= {"PCK-A-08"}
    with pytest.raises(NeedsInput) as e:
        prepare(env, pick_bin_id="PCK-A-08")
    assert list(e.value.data["missing"]) == ["owner_id"] and e.value.data["proposal"]["quantity"] > 0


def test_quantity_above_source_is_rejected(env):
    with pytest.raises(Invalid) as e:
        prepare(env, pick_bin_id="PCK-A-08", owner_id=operators(env)[0], quantity=10**6)
    assert "usable units" in e.value.message or "room" in e.value.message


def test_owner_must_have_forklift_and_be_on_shift(env):
    conn, clock = env
    with pytest.raises(Invalid) as e:                      # EMP-02 has no FORKLIFT skill
        prepare(env, pick_bin_id="PCK-A-08", owner_id="EMP-02")
    assert "FORKLIFT" in e.value.message and e.value.data["eligible"]
    conn.execute("UPDATE hr_roster SET status='LEAVE' WHERE staff_id='EMP-05' AND work_date=?", (clock.business_date(),))
    with pytest.raises(Invalid) as e:                      # UJ-09: on leave, with alternatives
        prepare(env, pick_bin_id="PCK-A-08", owner_id="EMP-05")
    assert "leave" in e.value.message and "EMP-05" not in [o["staff_id"] for o in e.value.data["eligible"]]


def test_wrong_bin_or_sku_is_refused(env):
    with pytest.raises(Invalid):
        prepare(env, pick_bin_id="RSV-A-01", owner_id="EMP-01")
    with pytest.raises(Invalid):
        prepare(env, pick_bin_id="PCK-A-08", sku_id="SKU-1001", owner_id="EMP-01")


def test_approve_creates_task_lines_notice_and_audit_without_moving_stock(env):
    conn, clock = env
    before = counts(conn)
    card = prepare(env, pick_bin_id="PCK-A-08", owner_id=operators(env)[0], quantity=30)
    assert counts(conn) == before
    out = engine.approve(conn, clock, card["preview_id"], card["content_hash"], CORR)
    ref = out["ref"]
    assert out["outcome"] == "committed" and ref.startswith("TSK-") and out["message"].endswith(f"Reference {ref}.")
    task = out["record"]
    assert (task["task_type"], task["status"], task["work_units"], task["target_key"]) == ("REPLENISH", "OPEN", 30, "PCK-A-08")
    assert sum(l["qty"] for l in task["lines"]) == 30 and {l["to_loc"] for l in task["lines"]} == {"PCK-A-08"}
    after = counts(conn)
    assert after["task_task"] == before["task_task"] + 1 and after["task_outbox"] == before["task_outbox"] + 1
    assert after["task_history"] == before["task_history"] + 1
    assert (after["stock"], after["wms_movement"]) == (before["stock"], before["wms_movement"])   # stock moves only when the task is closed
    events = [r[0] for r in conn.execute("SELECT event_type FROM sys_audit WHERE correlation_id=? ORDER BY audit_id", (CORR,))]
    assert events == ["PREVIEW", "APPROVED", "WRITE_OK"]
    assert conn.execute("SELECT status, result_ref FROM sys_preview").fetchone()[:] == ("APPROVED", ref)


def test_approving_twice_and_requesting_twice_creates_one_record(env):     # UJ-10
    conn, clock = env
    card = prepare(env, pick_bin_id="PCK-A-08", owner_id=operators(env)[0])
    first = engine.approve(conn, clock, card["preview_id"], card["content_hash"], CORR)
    n = counts(conn)
    again = engine.approve(conn, clock, card["preview_id"], card["content_hash"], CORR)
    assert again["outcome"] == "committed" and again["ref"] == first["ref"] and again["repeat"] and counts(conn) == n
    with pytest.raises(Conflict) as e:
        prepare(env, pick_bin_id="PCK-A-08", owner_id=operators(env)[0])
    assert e.value.data["existing_ref"] == first["ref"] and first["ref"] in e.value.message


def test_reject_changes_no_business_data_and_writes_one_audit_entry(env):    # UJ-04
    conn, clock = env
    card = prepare(env, pick_bin_id="PCK-A-08", owner_id=operators(env)[0])
    before = counts(conn)
    assert engine.reject(conn, clock, card["preview_id"], "COR-rej")["outcome"] == "rejected"
    assert counts(conn) == before
    assert [r[0] for r in conn.execute("SELECT event_type FROM sys_audit WHERE correlation_id='COR-rej'")] == ["REJECTED"]
    assert engine.approve(conn, clock, card["preview_id"], card["content_hash"], CORR)["outcome"] == "superseded"   # cannot approve a rejected preview


def test_state_change_before_approval_refuses_and_offers_a_fresh_preview(env):   # UJ-12
    conn, clock = env
    owner = operators(env)[0]
    card = prepare(env, pick_bin_id="PCK-A-08", owner_id=owner, quantity=30)
    conn.execute("UPDATE hr_roster SET status='LEAVE' WHERE staff_id=? AND work_date=?", (owner, clock.business_date()))
    before = counts(conn)
    out = engine.approve(conn, clock, card["preview_id"], card["content_hash"], CORR)
    assert out["outcome"] == "stale" and "leave" in out["message"] and counts(conn) == before
    assert conn.execute("SELECT status FROM sys_preview WHERE preview_id=?", (card["preview_id"],)).fetchone()[0] == "REFUSED"
    assert engine.refresh(conn, clock, card["preview_id"], CORR) is None        # same owner is still unavailable: nothing to re-offer


def test_write_failure_rolls_back_everything_and_says_so(env, monkeypatch):    # UJ-11
    conn, clock = env
    card = prepare(env, pick_bin_id="PCK-A-08", owner_id=operators(env)[0])
    spec = engine.ACTIONS["ACT-16"]

    def broken(conn, clock, data, corr):
        real(conn, clock, data, corr)
        raise RuntimeError("disk full")
    real = spec.commit
    monkeypatch.setitem(engine.ACTIONS, "ACT-16", type(spec)(**{**spec.__dict__, "commit": broken}))
    before = counts(conn)
    out = engine.approve(conn, clock, card["preview_id"], card["content_hash"], CORR)
    assert out["outcome"] == "failed" and "not saved" in out["message"] and counts(conn) == before
    assert conn.execute("SELECT status FROM sys_preview").fetchone()[0] == "PENDING"
    assert conn.execute("SELECT COUNT(*) FROM sys_audit WHERE event_type='WRITE_FAILED'").fetchone()[0] == 1


def test_approval_is_bound_to_exact_content(env):
    conn, clock = env
    card = prepare(env, pick_bin_id="PCK-A-08", owner_id=operators(env)[0], quantity=30)
    assert engine.approve(conn, clock, card["preview_id"], "0" * 64, CORR)["outcome"] == "stale"           # wrong fingerprint
    stored = json.loads(conn.execute("SELECT payload_json FROM sys_preview").fetchone()[0])
    stored["data"]["quantity"] = 60                                                                          # tampering with the stored content
    conn.execute("UPDATE sys_preview SET payload_json=?", (json.dumps(stored),))
    out = engine.approve(conn, clock, card["preview_id"], card["content_hash"], CORR)
    assert out["outcome"] == "invalid" and conn.execute("SELECT COUNT(*) FROM task_task WHERE created_by='copilot'").fetchone()[0] == 0


def test_edit_supersedes_and_only_one_preview_is_pending(env):
    conn, clock = env
    card = prepare(env, pick_bin_id="PCK-A-08", owner_id=operators(env)[0], quantity=30)
    out = engine.edit(conn, clock, card["preview_id"], {"quantity": 20}, CORR)
    assert out["outcome"] == "edited" and dict(out["card"]["lines"])["Quantity"] == "20 units"
    assert out["card"]["content_hash"] != card["content_hash"]
    statuses = [r[0] for r in conn.execute("SELECT status FROM sys_preview ORDER BY preview_id")]
    assert statuses == ["SUPERSEDED", "PENDING"]
    bad = engine.edit(conn, clock, out["card"]["preview_id"], {"quantity": 10**6}, CORR)       # an invalid edit keeps the old preview
    assert bad["outcome"] == "edit_failed" and engine.pending(conn, CONV)["preview_id"] == out["card"]["preview_id"]
    assert engine.approve(conn, clock, card["preview_id"], card["content_hash"], CORR)["outcome"] == "superseded"