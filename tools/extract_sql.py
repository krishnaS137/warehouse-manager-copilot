"""One-off helper: build backend/sql/schema.sql and reference.sql from the
Phase 4 handoff text, so nothing is retyped. Usage:
    python tools/extract_sql.py path/to/handoff.txt
Do not commit the handoff itself."""
import sys
from pathlib import Path

lines = Path(sys.argv[1]).read_text(encoding="utf-8").splitlines()
starts = lambda p: next(i for i, l in enumerate(lines) if l.startswith(p))


def block(first, last_prefix, skip_sql_marker=True):
    a, b = starts(first) + 1, starts(last_prefix)
    body = lines[a:b]
    while body and (body[0].strip() == "sql" or not body[0].strip()):
        body = body[1:]
    return body


schema = block("6.3 schema.sql", "6.4 Views")
views = block("6.4 Views", "Reconciliation test")
while views and not views[-1].strip():
    views.pop()
reference = block("6.5 reference.sql", "6.6 Stock movement rules")

out = Path(__file__).resolve().parent.parent / "backend" / "sql"
(out / "schema.sql").write_text("\n".join(schema + [""] + views) + "\n", encoding="utf-8")
(out / "reference.sql").write_text("\n".join(reference) + "\n", encoding="utf-8")
print("wrote", out / "schema.sql", out / "reference.sql")