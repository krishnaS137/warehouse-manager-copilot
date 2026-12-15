"""The web API with a scripted model: chat -> preview -> Approve, the read views, and code-only recommendation previews."""
import pytest
from fastapi.testclient import TestClient

from app.api import create_app
from app.config import Settings
from app.db import connect
from app.service import Copilot, make_checkpointer
from fakes import ScriptedLLM
from tests_support import demo_conn

CID = "CNV-web1"
ROUTE_EXE = {"route": "execution", "reason": "asks to assign", "execution_request": "Assign replenishment"}


@pytest.fixture
def world(tmp_path):
    db, cp = str(tmp_path / "w.db"), str(tmp_path / "cp.db")
    conn, clock = demo_conn(db)
    conn.close()
    return Settings(db, "Asia/Kolkata", "", "", "", "", "", cp), clock, cp


def client(world, llm=None):
    s, clock, cp = world
    return TestClient(create_app(s, Copilot(s, llm or ScriptedLLM(), clock, make_checkpointer(cp))))


def rows(world, sql, *p):
    c = connect(world[0].db_path)
    try:
        return [tuple(r) for r in c.execute(sql, p)]
    finally:
        c.close()


def test_health_index_and_bad_conversation_id(world):
    c = client(world)
    assert c.get("/api/health").json()["now"].endswith("IST")
    assert "Warehouse Manager Copilot" in c.get("/").text
    assert c.post("/api/chat", json={"conversation_id": "../x", "message": "hi"}).status_code == 400
    assert c.post("/api/chat", json={"conversation_id": CID, "message": ""}).status_code == 422


def test_chat_preview_approve_then_every_view_shows_it(world):
    llm = ScriptedLLM(structured=[ROUTE_EXE], steps=[("prepare_act_16", {"pick_bin_id": "PCK-A-08", "owner_id": "EMP-01"})])
    c = client(world, llm)
    out = c.post("/api/chat", json={"conversation_id": CID, "message": "Replenish PCK-A-08, give it to EMP-01"}).json()
    assert out["state"] == "waiting_approval" and out["preview"]["inputs"]["pick_bin_id"] == "PCK-A-08"
    assert rows(world, "SELECT COUNT(*) FROM task_task WHERE created_by='copilot'") == [(0,)]            # a preview writes nothing
    assert c.get("/api/state", params={"conversation_id": CID}).json()["preview"]["preview_id"] == out["preview"]["preview_id"]

    done = c.post("/api/decide", json={"conversation_id": CID, "preview_id": out["preview"]["preview_id"], "decision": "approve",
                                       "content_hash": out["preview"]["content_hash"]}).json()
    assert done["state"] == "success" and "TSK-" in done["reply"] and done["preview"] is None
    ref = c.get("/api/created").json()["items"][0]["ref"]
    assert ref.startswith("TSK-") and c.get(f"/api/records/{ref}").json()["record"]["status"] == "OPEN"
    assert any(m["linked_ref"] == ref for m in c.get("/api/outbox").json()["items"])
    assert any(a["event_type"] == "WRITE_OK" and a["entity_ref"] == ref for a in c.get("/api/audit").json()["items"])
    assert c.get("/api/records/NOPE-1").json()["error"]
    again = c.post("/api/decide", json={"conversation_id": CID, "preview_id": out["preview"]["preview_id"], "decision": "approve"}).json()
    assert again["state"] == "failed" and rows(world, "SELECT COUNT(*) FROM task_task WHERE created_by='copilot'") == [(1,)]   # a second click writes nothing


def test_wrong_hash_is_not_an_approval(world):
    c = client(world)
    out = c.post("/api/recommendations/preview", json={"conversation_id": CID, "action_code": "ACT-21", "inputs": {"order_id": "SO-000002"}, "extra": {"owner_id": "EMP-01"}}).json()
    bad = c.post("/api/decide", json={"conversation_id": CID, "preview_id": out["preview"]["preview_id"], "decision": "approve", "content_hash": "0" * 64}).json()
    assert bad["state"] == "waiting_approval" and "not the one I have on record" in bad["reply"] and rows(world, "SELECT status FROM erp_order WHERE order_id='SO-000002'") == [("OPEN",)]


def test_recommendations_are_ready_previews_made_by_code_and_still_need_approval(world):
    c = client(world)                                                                                    # no model is scripted: none may be called
    recs = c.get("/api/recommendations").json()["items"]
    assert 1 <= len(recs) <= 3 and all(r["action_code"].startswith("ACT-") for r in recs)
    pick = next(r for r in recs if r["action_code"] == "ACT-21")
    need = c.post("/api/recommendations/preview", json={"conversation_id": CID, "action_code": pick["action_code"], "inputs": pick["inputs"]}).json()
    assert need["state"] == "needs_input" and need["missing"]["owner_id"]                                # who does it is the manager's call
    owner = need["missing"]["owner_id"][0]["staff_id"]
    short = c.post("/api/recommendations/preview", json={"conversation_id": CID, "action_code": "ACT-21", "inputs": pick["inputs"], "extra": {"owner_id": owner}}).json()
    assert short["state"] == "failed" and "partial picks" in short["message"]                           # the demo order really is short of stock: code refuses, no preview
    ready = c.post("/api/recommendations/preview", json={"conversation_id": CID, "action_code": "ACT-21", "inputs": {"order_id": "SO-000002"}, "extra": {"owner_id": owner}}).json()
    assert ready["state"] == "waiting_approval" and rows(world, "SELECT COUNT(*) FROM task_task WHERE created_by='copilot'") == [(0,)]
    busy = c.post("/api/recommendations/preview", json={"conversation_id": CID, "action_code": "ACT-22", "inputs": {"order_id": "SO-000645"}}).json()
    assert busy["state"] == "waiting_approval" and busy["preview"]["preview_id"] == ready["preview"]["preview_id"]   # one preview at a time
    done = c.post("/api/decide", json={"conversation_id": CID, "preview_id": ready["preview"]["preview_id"], "decision": "approve",
                                       "content_hash": ready["preview"]["content_hash"]}).json()
    assert done["state"] == "success" and rows(world, "SELECT status FROM erp_order WHERE order_id='SO-000002'") == [("PICKING",)]


def test_edit_and_reject_work_on_a_preview_made_outside_the_graph(world):
    c = client(world)
    body = {"conversation_id": CID, "action_code": "ACT-22", "inputs": {"order_id": "SO-000645", "new_priority": "HIGH", "reason": "customer called"}}
    first = c.post("/api/recommendations/preview", json=body).json()["preview"]
    assert first["inputs"]["new_priority"] == "HIGH"
    edited = c.post("/api/decide", json={"conversation_id": CID, "preview_id": first["preview_id"], "decision": "edit", "changes": {"new_priority": "URGENT"}}).json()
    assert edited["state"] == "waiting_approval" and edited["preview"]["preview_id"] != first["preview_id"] and edited["preview"]["inputs"]["new_priority"] == "URGENT"
    assert rows(world, "SELECT status FROM sys_preview WHERE preview_id=?", first["preview_id"]) == [("SUPERSEDED",)]
    gone = c.post("/api/decide", json={"conversation_id": CID, "preview_id": first["preview_id"], "decision": "approve", "content_hash": first["content_hash"]}).json()
    assert gone["state"] == "failed"                                                                      # the old preview can no longer be approved
    c.post("/api/decide", json={"conversation_id": CID, "preview_id": edited["preview"]["preview_id"], "decision": "reject"})
    assert rows(world, "SELECT priority FROM erp_order WHERE order_id='SO-000645'") == [("NORMAL",)]


def test_a_stale_preview_is_refused_and_writes_nothing(world):
    c = client(world)
    body = {"conversation_id": CID, "action_code": "ACT-22", "inputs": {"order_id": "SO-000645", "new_priority": "HIGH", "reason": "x"}}
    card = c.post("/api/recommendations/preview", json=body).json()["preview"]
    conn = connect(world[0].db_path)
    conn.execute("UPDATE erp_order SET priority='HIGH' WHERE order_id='SO-000645'")                     # someone else got there first
    conn.commit()
    conn.close()
    out = c.post("/api/decide", json={"conversation_id": CID, "preview_id": card["preview_id"], "decision": "approve", "content_hash": card["content_hash"]}).json()
    assert out["state"] == "failed" and rows(world, "SELECT COUNT(*) FROM erp_reprioritisation WHERE order_id='SO-000645' AND new_priority='HIGH'") == [(0,)]