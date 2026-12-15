"""   python -m app.cli serve                    the web app at             http://127.0.0.1:8000
    python -m app.cli reset --profile demo      rebuild the database
   python -m app.cli check-models             try each configured model: plain call, tool call, structured output
   python -m app.cli chat                     talk to the copilot in the terminal (approval prompts included)"""

import argparse
import os

from app.clock import Clock
from app.config import load_settings
from app.db import connect, init_db


def reset(a, s, clock):
    from seed.generate import seed
    for suffix in ("", "-wal", "-shm"):
        for path in (s.db_path, s.checkpoint_path):
            if os.path.exists(path + suffix):
                os.remove(path + suffix)
    conn = connect(s.db_path)
    init_db(conn)
    problems = seed(conn, clock, a.profile, a.days, a.rng_seed)
    bad = {k: v for k, v in problems.items() if v}
    print(f"seeded {s.db_path} profile={a.profile} date={clock.business_date()}", "OK" if not bad else f"PROBLEMS: {bad}")


def check_models(s):
    from pydantic import BaseModel
    from app.agents.tools import Tool
    from app.llm import ChatLLM, build_llm

    class Add(BaseModel):
        a: int
        b: int

    class Colour(BaseModel):
        colour: str

    secrets = [x for x in (s.gemini_api_key, s.groq_api_key) if len(x) > 8]

    def clean(text):                                   # never print a key, even if a provider error quotes it
        text = str(text)
        for k in secrets:
            text = text.replace(k, "***")
        return text
    add = Tool("add", "Add two integers", Add, lambda a: {"sum": a.a + a.b})
    for model, method in build_llm(s).models:
        name = f"{type(model).__name__} / {getattr(model, 'model', None) or getattr(model, 'model_name', '?')}"
        one = ChatLLM([(model, method)])
        for label, test in [("plain call", lambda: one._invoke(lambda m, _: m, "Reply with the single word OK.").content),
                            ("tool call", lambda: one.step([add], [("user", "Use the add tool for 2 and 3.")]).tool_calls[0]["name"]),
                            ("structured output", lambda: one.structured(Colour, [("user", "Pick any colour.")]).colour)]:
            try:
                print(f"PASS  {name}: {label} -> {str(test())[:40]!r}")
            except Exception as e:
                cause = e.__cause__ or e                # the provider's own error is the useful part
                print(f"FAIL  {name}: {label} -> {type(cause).__name__}: {clean(cause)[:300]}")


def chat(s, clock):
    from app.llm import build_llm
    from app.service import Copilot, make_checkpointer
    bot = Copilot(s, build_llm(s), clock, make_checkpointer(s.checkpoint_path))
    cid = "CNV-" + clock.now_iso()[:10].replace("-", "")
    print("Warehouse copilot (type 'exit' to quit). Conversation", cid)
    while True:
        text = input("\nYou: ").strip()
        if text.lower() in ("exit", "quit"):
            return
        if text:
            out = bot.message(cid, text)
            while True:
                print(f"\nCopilot [{out['state']}]: {out['reply']}")
                card = out["preview"]
                if out["state"] != "waiting_approval" or not card:
                    break
                print(f"\n--- PREVIEW {card['preview_id']}: {card['title']} ---")
                for label, value in card["lines"]:
                    print(f"  {label}: {value}")
                for w in card["warnings"]:
                    print(f"  ! {w}")
                choice = input("[a]pprove, [r]eject, [e]dit quantity, or Enter to decide later: ").strip().lower()
                if choice == "a":
                    out = bot.decide(cid, card["preview_id"], "approve", card["content_hash"])
                elif choice == "r":
                    out = bot.decide(cid, card["preview_id"], "reject")
                elif choice == "e":
                    out = bot.decide(cid, card["preview_id"], "edit", changes={"quantity": int(input("New quantity: "))})
                else:
                    break

def serve():
    import uvicorn
    uvicorn.run("app.api:app_from_env", factory=True, host="127.0.0.1", port=8000)

def main():
    p = argparse.ArgumentParser()
    p.add_argument("command", choices=["reset", "check-models", "chat", "serve"])
    p.add_argument("--profile", choices=["demo", "clean"], default="demo")
    p.add_argument("--days", type=int, default=21)
    p.add_argument("--rng-seed", type=int, default=42)
    a = p.parse_args()
    s = load_settings()
    clock = Clock.from_override(s.clock_override, s.timezone)
    {"reset": lambda: reset(a, s, clock), "check-models": lambda: check_models(s), "chat": lambda: chat(s, clock), "serve": serve}[a.command]()


if __name__ == "__main__":
    main()