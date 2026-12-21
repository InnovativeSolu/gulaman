#!/usr/bin/env python3
"""Back up / restore Gulaman orders. Run on your own computer, not on Vercel.

    .venv/bin/python backup.py                      # export -> ~/Backups/gulaman/gulaman-DATE.json (keeps 30)
    .venv/bin/python backup.py --restore FILE.json  # load a backup into an EMPTY orders table
    .venv/bin/python backup.py --from-sqlite FILE.db  # import orders from the old SQLite version (EMPTY table)

Needs DATABASE_URL (e.g. `set -a; source .env.local; set +a` first).
Use Neon's *direct* (non-pooled) connection string here if you have it; pooled works too.
"""
import argparse
import datetime
import decimal
import json
import os
import sqlite3
import sys

import psycopg
from psycopg.rows import dict_row

COLS = ["id", "customer_name", "contact", "order_date", "order_time", "items", "total",
        "delivery_fee", "down_payment", "note", "status", "created_at"]
KEEP = 30


def connect():
    url = os.environ.get("DATABASE_URL", "")
    if not url:
        sys.exit("backup: DATABASE_URL is not set.")
    return psycopg.connect(url, row_factory=dict_row, prepare_threshold=None)


def export(dest_dir):
    with connect() as con:
        # bandit B608 is a false positive here: COLS is a fixed tuple of column names in this file; no user input
        rows = con.execute(f"SELECT {', '.join(COLS)} FROM orders ORDER BY id").fetchall()  # nosec B608
    os.makedirs(dest_dir, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y-%m-%d_%H%M")
    path = os.path.join(dest_dir, f"gulaman-{stamp}.json")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"exported": stamp, "orders": rows}, f, ensure_ascii=False, indent=1,
                  default=lambda v: str(v) if isinstance(v, decimal.Decimal) else v)
    os.replace(tmp, path)
    old = sorted(n for n in os.listdir(dest_dir) if n.startswith("gulaman-") and n.endswith(".json"))
    for n in old[:-KEEP]:
        os.remove(os.path.join(dest_dir, n))
    print(f"Saved {len(rows)} orders to {path}")
    return path


def load(rows, source):
    with connect() as con:
        n = con.execute("SELECT count(*) AS n FROM orders").fetchone()["n"]
        if n:
            sys.exit(f"backup: orders table already has {n} rows; refusing to load {source} "
                     "on top. Restore only into an empty database.")
        with con.cursor() as cur:
            cur.executemany(
                # bandit B608 is a false positive here: fixed column names; the values go in as %s parameters
                f"INSERT INTO orders ({', '.join(COLS)}) OVERRIDING SYSTEM VALUE "  # nosec B608
                f"VALUES ({', '.join(['%s'] * len(COLS))})",
                [[r.get(c) for c in COLS] for r in rows])
        # keep new ids above the restored ones
        con.execute("SELECT setval(pg_get_serial_sequence('orders', 'id'), "
                    "GREATEST((SELECT max(id) FROM orders), 1))")
    print(f"Loaded {len(rows)} orders from {source}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--restore", metavar="FILE.json")
    g.add_argument("--from-sqlite", metavar="FILE.db")
    ap.add_argument("--dir", default=os.path.join(os.path.expanduser("~"), "Backups", "gulaman"))
    a = ap.parse_args()
    if a.restore:
        with open(a.restore, encoding="utf-8") as f:
            load(json.load(f)["orders"], a.restore)
    elif a.from_sqlite:
        src = sqlite3.connect(f"file:{a.from_sqlite}?mode=ro", uri=True)
        src.row_factory = sqlite3.Row
        load([dict(r) for r in src.execute("SELECT * FROM orders ORDER BY id")], a.from_sqlite)
        src.close()
    else:
        export(a.dir)


if __name__ == "__main__":
    main()
