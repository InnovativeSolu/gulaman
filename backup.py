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

# In restore order: order_items points at the other two. orders.form_id is left out: it only matters while saving.
TABLES = {
    "products": ["id", "name", "price", "cost", "active", "deleted_at"],
    "orders": ["id", "customer_name", "contact", "address", "order_date", "order_time", "items", "total",
               "discount", "delivery_fee", "down_payment", "note", "cancel_reason", "status", "created_at", "deleted_at"],
    "order_items": ["id", "order_id", "product_id", "product_name", "unit_price", "unit_cost", "qty"],
    "accounts": ["id", "username", "role", "pw_hash", "active", "mark", "created_at"],
    "activity": ["id", "at", "who", "action", "kind", "ref", "name", "changes"],
}
KEEP = 30


def connect():
    url = os.environ.get("DATABASE_URL", "")
    if not url:
        sys.exit("backup: DATABASE_URL is not set.")
    return psycopg.connect(url, row_factory=dict_row, prepare_threshold=None)


def export(dest_dir):
    with connect() as con:
        # One snapshot for all tables, so an order saved meanwhile can't be half in the backup.
        con.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        data = {}
        for t in TABLES:
            # The live database gets new tables only when the app is deployed; until then, skip them.
            if con.execute("SELECT to_regclass(%s) AS t", (t,)).fetchone()["t"] or t == "orders":
                # bandit B608 is a false positive here: t is a fixed table name from this file; no user input
                data[t] = con.execute(f"SELECT * FROM {t} ORDER BY id").fetchall()  # nosec B608
    os.makedirs(dest_dir, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y-%m-%d_%H%M")
    path = os.path.join(dest_dir, f"gulaman-{stamp}.json")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"exported": stamp, **data}, f, ensure_ascii=False, indent=1,
                  default=lambda v: str(v) if isinstance(v, decimal.Decimal) else v)
    os.chmod(tmp, 0o600)       # customers' data and password hashes: only for this user
    os.replace(tmp, path)
    old = sorted(n for n in os.listdir(dest_dir) if n.startswith("gulaman-") and n.endswith(".json"))
    for n in old[:-KEEP]:
        os.remove(os.path.join(dest_dir, n))
    print(f"Saved {len(data['orders'])} orders to {path}")
    return path


def load(data, source):
    """data: {table: rows}. Backups from before products have only "orders"."""
    with connect() as con:
        for t, cols in TABLES.items():
            rows = data.get(t) or []
            if not rows:
                continue
            # bandit B608 is a false positive below: fixed table and column names; values go in as %s
            n = con.execute(f"SELECT count(*) AS n FROM {t}").fetchone()["n"]  # nosec B608
            if n:
                sys.exit(f"backup: {t} table already has {n} rows; refusing to load {source} "
                         "on top. Restore only into an empty database.")
            with con.cursor() as cur:
                cur.executemany(
                    f"INSERT INTO {t} ({', '.join(cols)}) OVERRIDING SYSTEM VALUE "  # nosec B608
                    f"VALUES ({', '.join(['%s'] * len(cols))})",
                    [[r.get(c) for c in cols] for r in rows])
            # keep new ids above the restored ones
            con.execute(f"SELECT setval(pg_get_serial_sequence('{t}', 'id'), "  # nosec B608
                        f"(SELECT max(id) FROM {t}))")
    print(f"Loaded {len(data['orders'])} orders from {source}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--restore", metavar="FILE.json")
    g.add_argument("--from-sqlite", metavar="FILE.db")
    ap.add_argument("--dir", default=os.path.join(os.path.expanduser("~"), "Backups", "gulaman"))
    a = ap.parse_args()
    if a.restore:
        with open(a.restore, encoding="utf-8") as f:
            load(json.load(f), a.restore)
    elif a.from_sqlite:
        src = sqlite3.connect(f"file:{a.from_sqlite}?mode=ro", uri=True)
        src.row_factory = sqlite3.Row
        load({"orders": [dict(r) for r in src.execute("SELECT * FROM orders ORDER BY id")]}, a.from_sqlite)
        src.close()
    else:
        export(a.dir)


if __name__ == "__main__":
    main()
