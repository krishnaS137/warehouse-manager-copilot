"""FastAPI HTTP tests: chat lock (409), approve/edit/reject, records/outbox/audit, restart recovery, degraded insights."""
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from app.agent.gateway import ModelGateway, ProviderSpec
from app.agent.graph import CoordinatorDecision
from app.clock import Clock
from app.config import Settings
from app.db import reset_db
from app.main import create_app
from app.seed import seed_database
from tests.test_agent import ScriptedModel


def _build_api_client(tmp_path, clock: Clock):
    db_file = tmp_path / "api_wh.db"
    ckpt_file = tmp_path / "api_ckpt.db"
    if not db_file.exists():
        c = reset_db(db_file, clock=clock)
        seed_database(c, clock, days=21, profile="demo", rng_seed=42)
        c.close()

    settings = Settings(
        db_path=str(db_file),
        checkpoint_db_path=str(ckpt_file),
        timezone="Asia/Kolkata",
        clock_override="",
        gemini_api_key="",
        gemini_model="gemini-3.5-flash",
        gemini_fallback_model="gemini-3.5-flash-lite",
        groq_api_key="",
        groq_model="openai/gpt-oss-120b",
    )

    def struct_fn(_msgs):
        return CoordinatorDecision(route="execution", goal="Prepare replenishment")

    def tool_fn(msgs):
        if any(m.type == "tool" for m in msgs):
            return AIMessage(content="Replenishment preview prepared for SKU-1008.")
        return AIMessage(content="", tool_calls=[{"name": "prepare_warehouse_task", "args": {"action_code": "ACT-16", "sku_id": "SKU-1008", "operator": "Ravi Chauhan", "qty": 20}, "id": "t1", "type": "tool_call"}])

    gw = ModelGateway(settings, [ProviderSpec("mock", "m1", ScriptedModel(struct_fn, tool_fn))])
    return TestClient(create_app(settings=settings, clock=clock, gateway=gw))


def test_full_http_approval_lock_edit_restart_and_degraded_insights(tmp_path, clock):
    client = _build_api_client(tmp_path, clock)

    assert client.get("/api/health").json()["business_date"] == "2026-12-12"
    cid = client.post("/api/conversations").json()["conversation_id"]

    # Chat produces pending preview & server locks further chat messages with HTTP 409
    r_msg = client.post(f"/api/conversations/{cid}/messages", json={"message": "Replenish SKU-1008 using Ravi Chauhan"})
    assert r_msg.status_code == 200
    prv = r_msg.json()["preview"]
    assert prv["action_code"] == "ACT-16"

    r_lock = client.post(f"/api/conversations/{cid}/messages", json={"message": "Anything else"})
    assert r_lock.status_code == 409

    # Edit preview -> supersedes old preview
    r_edit = client.post(f"/api/previews/{prv['preview_id']}/edit", json={"expected_content_hash": prv["content_hash"], "edit_patch": {"qty": 25}})
    assert r_edit.status_code == 200
    new_prv = r_edit.json()["preview"]
    assert new_prv["payload"]["qty"] == 25

    # Simulate app restart (new TestClient against same DB) -> pending preview still restored (UJ-28)
    restarted = _build_api_client(tmp_path, clock)
    conv_state = restarted.get(f"/api/conversations/{cid}").json()
    assert conv_state["pending_preview"]["preview_id"] == new_prv["preview_id"]

    # Approve after restart -> record retrievable in /records, /outbox, /audit
    r_app = restarted.post(f"/api/previews/{new_prv['preview_id']}/approve", json={"expected_content_hash": new_prv["content_hash"]})
    assert r_app.status_code == 200
    tsk_id = r_app.json()["result_ref"]
    assert restarted.get(f"/api/records/task/{tsk_id}").json()["task_id"] == tsk_id
    assert any(m["linked_ref"] == tsk_id for m in restarted.get("/api/outbox").json()["messages"])
    assert any(e["entity_ref"] == tsk_id for e in restarted.get("/api/audit").json()["events"])

    # Direct deterministic insight endpoint works without LLM
    ins10 = restarted.get("/api/insights/INS-10").json()
    assert ins10["capability"] == "INS-10" and len(ins10["items"]) >= 1