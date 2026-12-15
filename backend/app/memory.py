"""Conversation memory (D14): the last 10 turns plus a small structured working memory, both in the database."""
import json

KEEP = ("kind", "status", "class", "flags", "bin_id", "sku_id", "sku_name", "name", "order_id", "customer", "delivery_id", "supplier",
        "batch_id", "shift", "zone_code", "staff_id", "task_id", "cnt_id", "usable_qty", "min_units", "suggested_replenish_qty",
        "free_reserve_qty", "available", "min_level", "qty", "priority", "fill_pct", "title", "category", "rank")
MAX_ITEMS = 15


def ensure_conversation(conn, clock, cid: str):
    conn.execute("INSERT OR IGNORE INTO sys_conversation VALUES (?,?)", (cid, clock.now_iso()))


def add_turn(conn, clock, cid: str, role: str, text: str):
    n = conn.execute("SELECT COALESCE(MAX(turn_no),0)+1 FROM sys_turn WHERE conversation_id=?", (cid,)).fetchone()[0]
    conn.execute("INSERT INTO sys_turn VALUES (?,?,?,?,?)", (cid, n, role, text, clock.now_iso()))


def recent_turns(conn, cid: str, n: int = 10) -> list[tuple[str, str]]:
    rows = conn.execute("SELECT role, text FROM sys_turn WHERE conversation_id=? ORDER BY turn_no DESC LIMIT ?", (cid, n)).fetchall()
    return [(r["role"], r["text"]) for r in reversed(rows)]


def load(conn, cid: str) -> dict:
    r = conn.execute("SELECT memory_json FROM sys_working_memory WHERE conversation_id=?", (cid,)).fetchone()
    return json.loads(r[0]) if r else {}


def save(conn, clock, cid: str, memory: dict):
    conn.execute("INSERT INTO sys_working_memory VALUES (?,?,?) ON CONFLICT(conversation_id) DO UPDATE SET "
                 "memory_json=excluded.memory_json, updated_at=excluded.updated_at", (cid, json.dumps(memory), clock.now_iso()))


def remember_results(memory: dict, envelopes: list[dict]) -> dict:
    """Number the items the manager has just been shown, so "the first one" and "it" can be resolved (UJ-28)."""
    if not envelopes:
        return memory
    numbered = []
    for env in envelopes:
        for item in env["items"][:MAX_ITEMS]:
            numbered.append({"n": len(numbered) + 1, "from": env["capability"], **{k: item[k] for k in KEEP if item.get(k) is not None}})
    numbered = numbered[:MAX_ITEMS]
    return {**memory, "results": numbered, "as_of": envelopes[-1]["as_of"], "focus": numbered[0] if len(numbered) == 1 else None}


def remember_created(memory: dict, ref: str) -> dict:
    return {**memory, "last_created": ref}


def context_block(conn, cid: str) -> str:
    turns = recent_turns(conn, cid)
    mem = load(conn, cid)
    out = ["CONVERSATION SO FAR (oldest first):"] + ([f"{role.title()}: {text[:600]}" for role, text in turns] or ["(new conversation)"])
    if mem.get("results"):
        out.append(f"\nWORKING MEMORY. Latest results shown to the manager, as of {mem.get('as_of')}, numbered in display order:")
        out += [f"{r['n']}. " + ", ".join(f"{k}={v}" for k, v in r.items() if k != "n") for r in mem["results"]]
        out.append("Focus (the one item in view): " + (json.dumps(mem["focus"]) if mem.get("focus") else "none, several items were shown"))
    if mem.get("last_created"):
        out.append(f"Last record created in this conversation: {mem['last_created']}")
    return "\n".join(out)