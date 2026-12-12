"""Run analysis/sql/*.sql against DATABASE_URL and print the results as tables.

    python analysis/run_sql.py            # all queries
    python analysis/run_sql.py q2 q5      # selected queries
"""
import sys
from pathlib import Path

import psycopg
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.db import default_url  # noqa: E402


def show(rows):
    if not rows:
        print("(no rows)")
        return
    cols = list(rows[0].keys())
    cells = [[("" if r[c] is None else str(r[c])) for c in cols] for r in rows]
    widths = [max(len(c), *(len(row[i]) for row in cells)) for i, c in enumerate(cols)]
    print(" | ".join(c.ljust(w) for c, w in zip(cols, widths)))
    print("-+-".join("-" * w for w in widths))
    for row in cells:
        print(" | ".join(v.ljust(w) for v, w in zip(row, widths)))


def main():
    load_dotenv(ROOT / ".env")
    wanted = sys.argv[1:]
    files = sorted((Path(__file__).parent / "sql").glob("q*.sql"))
    with psycopg.connect(default_url(), row_factory=psycopg.rows.dict_row) as conn:
        for f in files:
            if wanted and not any(f.name.startswith(w) for w in wanted):
                continue
            print(f"\n== {f.name} ==")
            show(conn.execute(f.read_text(encoding="utf-8")).fetchall())


if __name__ == "__main__":
    main()
