"""python -m app.cli reset --profile demo   (drops the DB file, rebuilds schema, seeds)."""
import argparse
import os

from app.clock import Clock
from app.config import load_settings
from app.db import connect, init_db
from seed.generate import seed


def main():
    p = argparse.ArgumentParser()
    p.add_argument("command", choices=["reset"])
    p.add_argument("--profile", choices=["demo", "clean"], default="demo")
    p.add_argument("--days", type=int, default=21)
    p.add_argument("--rng-seed", type=int, default=42)
    a = p.parse_args()
    s = load_settings()
    clock = Clock.from_override(s.clock_override, s.timezone)
    for suffix in ("", "-wal", "-shm"):
        if os.path.exists(s.db_path + suffix):
            os.remove(s.db_path + suffix)
    conn = connect(s.db_path)
    init_db(conn)
    problems = seed(conn, clock, a.profile, a.days, a.rng_seed)
    bad = {k: v for k, v in problems.items() if v}
    print(f"seeded {s.db_path} profile={a.profile} date={clock.business_date()}", "OK" if not bad else f"PROBLEMS: {bad}")


if __name__ == "__main__":
    main()