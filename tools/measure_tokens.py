"""Measure estimated and recorded LLM token burn & API call latency across prompts, schemas, tools, and live DB."""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT_DIR / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from langchain_core.utils.function_calling import convert_to_openai_tool

from app.agent.graph import (
    COORDINATOR_PROMPT,
    EXECUTION_PROMPT,
    INSIGHTS_PROMPT,
    PREVIEW_EDIT_ROUTER_PROMPT,
    _format_context_block,
)
from app.agent.tools import build_toolsets
from app.clock import Clock
from app.db import connect, init_db
from app.seed import seed_database


def approx_tokens(text: str) -> int:
    """Rough ~4 chars/token heuristic for quick local comparison."""
    return (len(text) + 3) // 4


def _print_row(label: str, chars: int, extra: str = "") -> None:
    tok = (chars + 3) // 4
    suffix = f"  ({extra})" if extra else ""
    print(f"  {label:<42} {chars:>7,} chars  ~{tok:>6,} tok{suffix}")


def measure_synthetic() -> None:
    """Measure prompts, tool schemas, and tool outputs against a seeded demo DB."""
    conn = connect(":memory:")
    init_db(conn)
    clock = Clock.from_override("2026-12-12T09:30:00Z")
    seed_database(conn, clock, days=21, profile="demo", rng_seed=42)

    mem: dict = {"displayed_lists": [], "recent_refs": [f"PRV-{i:06d}" for i in range(1, 16)], "focus": None}
    ins_tools, exec_tools, _ = build_toolsets(conn, clock, "bench-conv", "corr-bench", mem)

    print("=== 1. SYSTEM PROMPTS ===")
    prompt_chars = {}
    for name, txt in (
        ("COORDINATOR_PROMPT", COORDINATOR_PROMPT),
        ("INSIGHTS_PROMPT", INSIGHTS_PROMPT),
        ("EXECUTION_PROMPT", EXECUTION_PROMPT),
        ("PREVIEW_EDIT_ROUTER_PROMPT", PREVIEW_EDIT_ROUTER_PROMPT),
    ):
        prompt_chars[name] = len(txt)
        _print_row(name, len(txt))

    print("\n=== 2. TOOL SCHEMAS (SENT ON EVERY TOOL-LOOP STEP) ===")
    ins_schema = json.dumps([convert_to_openai_tool(t) for t in ins_tools], separators=(",", ":"))
    exec_schema = json.dumps([convert_to_openai_tool(t) for t in exec_tools], separators=(",", ":"))
    _print_row(f"insights_tools ({len(ins_tools)} tools)", len(ins_schema))
    _print_row(f"execution_tools ({len(exec_tools)} tools)", len(exec_schema))

    print("\n=== 3. TOOL OUTPUTS (SEEDED DEMO DB) ===")
    tool_sizes: dict[str, int] = {}
    for t in ins_tools:
        if t.name in ("tool_lookup_records", "tool_get_conversation_lists"):
            continue
        out = t.invoke({})
        tool_sizes[t.name] = len(out)
        _print_row(t.name, len(out))

    # Measure parameterized / heavy variants
    inv_all = next(t for t in ins_tools if t.name == "tool_inventory_and_bins").invoke({"low_only": False})
    tool_sizes["tool_inventory_and_bins(low_only=False)"] = len(inv_all)
    _print_row("tool_inventory_and_bins(low_only=False)", len(inv_all))

    for et in ("task", "sku", "order", "batch"):
        out = next(t for t in ins_tools if t.name == "tool_lookup_records").invoke({"entity_type": et})
        tool_sizes[f"tool_lookup_records({et})"] = len(out)
        _print_row(f"tool_lookup_records({et})", len(out))

    staff_out = next(t for t in exec_tools if t.name == "tool_resolve_staff").invoke({})
    tool_sizes["tool_resolve_staff()"] = len(staff_out)
    _print_row("tool_resolve_staff()", len(staff_out))

    lists_out = next(t for t in ins_tools if t.name == "tool_get_conversation_lists").invoke({})
    tool_sizes["tool_get_conversation_lists()"] = len(lists_out)
    _print_row("tool_get_conversation_lists()", len(lists_out), f"{len(mem['displayed_lists'])} stored lists")

    # Simulate realistic 6-turn conversation context block
    sample_turns = [
        {"role": "MANAGER", "text": "Which picking bins are low on stock?"},
        {"role": "COPILOT", "text": "Several picking bins are below minimum: " + ("Herbal Shampoo, Instant Coffee, Hand Sanitiser. " * 6)},
        {"role": "MANAGER", "text": "Which outbound orders are at risk?"},
        {"role": "COPILOT", "text": "Five orders are at risk of missing cutoff today. " + ("Order details summary. " * 6)},
        {"role": "MANAGER", "text": "Assign replenishment for the low bins to Ravi Chauhan"},
    ]
    ctx_block = _format_context_block(sample_turns, mem)
    print("\n=== 4. CONTEXT BLOCK & ESTIMATED TURN BURN ===")
    _print_row("_format_context_block (5 turns + mem)", len(ctx_block))

    # Typical Execution turn: Coordinator + 2-step execution (get_lists -> prepare)
    coord_in = prompt_chars["COORDINATOR_PROMPT"] + len(ctx_block) + 60
    exec_step1_in = prompt_chars["EXECUTION_PROMPT"] + len(exec_schema) + len(ctx_block) + 60
    exec_step2_in = exec_step1_in + tool_sizes["tool_get_conversation_lists()"] + 120
    total_exec_turn = coord_in + exec_step1_in + exec_step2_in
    _print_row("Est. Coordinator call (input)", coord_in)
    _print_row("Est. Execution step 1 (input)", exec_step1_in)
    _print_row("Est. Execution step 2 w/ lists (input)", exec_step2_in)
    _print_row("TOTAL est. 2-step Execution turn (input)", total_exec_turn)

    conn.close()


def measure_live_db(db_path: Path) -> None:
    """Inspect real sys_audit AGENT_CALL latencies, token metadata (if present), and working memory size."""
    print(f"\n=== 5. LIVE DB TELEMETRY ({db_path}) ===")
    if not db_path.exists():
        print("  Database file not found; skipping live DB telemetry.")
        return

    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        tables = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        if "sys_audit" not in tables:
            print("  Database has no schema tables yet (run `python -m app.cli seed` to populate).")
            return

        rows = conn.execute(
            "SELECT entity_ref, detail_json FROM sys_audit WHERE event_type='AGENT_CALL' ORDER BY audit_id DESC LIMIT 200"
        ).fetchall()
        if not rows:
            print("  No AGENT_CALL audit events recorded yet.")
        else:
            by_role: dict[str, list[dict]] = {}
            for r in rows:
                try:
                    d = json.loads(r["detail_json"] or "{}")
                except json.JSONDecodeError:
                    continue
                by_role.setdefault(d.get("role") or r["entity_ref"] or "UNKNOWN", []).append(d)

            print(f"  Recent AGENT_CALL events analyzed: {len(rows)}")
            for role, items in sorted(by_role.items()):
                ok = [i for i in items if i.get("outcome") == "OK"]
                durs = [int(i["duration_ms"]) for i in items if isinstance(i.get("duration_ms"), (int, float))]
                avg_ms = round(sum(durs) / len(durs)) if durs else 0
                max_ms = max(durs) if durs else 0
                in_toks = [int(i["input_tokens"]) for i in items if isinstance(i.get("input_tokens"), (int, float))]
                out_toks = [int(i["output_tokens"]) for i in items if isinstance(i.get("output_tokens"), (int, float))]
                tok_msg = (
                    f"avg_in={round(sum(in_toks)/len(in_toks))} avg_out={round(sum(out_toks)/len(out_toks))}"
                    if in_toks
                    else "token counts not yet logged in sys_audit"
                )
                print(
                    f"  Role {role:<14} calls={len(items):<3} ok={len(ok):<3} "
                    f"avg_latency={avg_ms:>5}ms max={max_ms:>5}ms  ({tok_msg})"
                )

        mem_rows = conn.execute("SELECT conversation_id, LENGTH(memory_json) AS bytes FROM sys_working_memory ORDER BY bytes DESC LIMIT 5").fetchall()
        if mem_rows:
            print("\n  Largest sys_working_memory rows:")
            for mr in mem_rows:
                _print_row(f"conv {mr['conversation_id']}", int(mr["bytes"]))
    finally:
        conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Measure Warehouse Copilot token burn and API/LLM latency.")
    parser.add_argument("--db", default=str(BACKEND_DIR / "data" / "warehouse.db"), help="Path to SQLite DB for live telemetry")
    args = parser.parse_args()
    measure_synthetic()
    measure_live_db(Path(args.db))


if __name__ == "__main__":
    main()
