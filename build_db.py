#!/usr/bin/env python3
"""Build a fast SQLite + FTS5 database from lifemap_hierarchy.json."""

import sqlite3
import time
from pathlib import Path

import orjson

JSON_PATH = Path("/home/icarus/lifemap_hierarchy.json")
DB_PATH = Path("/home/icarus/lifemap-viewer/taxonomy.db")


def iter_tree(root: dict):
    """Iterative DFS yielding (taxid, parent_taxid, name, rank, common_name, child_count, depth, age_mya)."""
    stack = [(root, None, 0)]
    while stack:
        node, parent_taxid, depth = stack.pop()
        children = node.get("children") or []
        taxid = node["taxid"]
        yield (
            taxid,
            parent_taxid,
            node["name"],
            node.get("rank", "no rank"),
            node.get("common_name"),
            len(children),
            depth,
            node.get("age_mya"),
        )
        # Push in reverse so earlier children are visited first
        for child in reversed(children):
            stack.append((child, taxid, depth + 1))


def main() -> None:
    t0 = time.time()
    if DB_PATH.exists():
        DB_PATH.unlink()

    print(f"Loading {JSON_PATH}...", flush=True)
    root = orjson.loads(JSON_PATH.read_bytes())
    print(f"Loaded JSON in {time.time() - t0:.2f}s. Creating SQLite DB...", flush=True)

    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA journal_mode = OFF;")
    conn.execute("PRAGMA synchronous = OFF;")
    conn.execute("PRAGMA temp_store = MEMORY;")
    conn.execute("PRAGMA cache_size = -200000;")

    conn.execute(
        """
        CREATE TABLE taxa (
            taxid INTEGER PRIMARY KEY,
            parent_taxid INTEGER,
            name TEXT NOT NULL,
            rank TEXT NOT NULL,
            common_name TEXT,
            child_count INTEGER NOT NULL,
            depth INTEGER NOT NULL,
            age_mya REAL
        );
        """
    )

    batch = []
    inserted = 0
    for row in iter_tree(root):
        batch.append(row)
        if len(batch) >= 50000:
            conn.executemany(
                "INSERT INTO taxa (taxid, parent_taxid, name, rank, common_name, child_count, depth, age_mya) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                batch,
            )
            inserted += len(batch)
            batch.clear()
            if inserted % 500000 == 0:
                print(f"  Inserted {inserted:,} rows...", flush=True)

    if batch:
        conn.executemany(
            "INSERT INTO taxa (taxid, parent_taxid, name, rank, common_name, child_count, depth, age_mya) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            batch,
        )
        inserted += len(batch)

    del root
    print(f"Inserted all {inserted:,} rows in {time.time() - t0:.2f}s. Building indexes...", flush=True)

    conn.execute("CREATE INDEX idx_parent ON taxa(parent_taxid, name, taxid);")
    conn.execute("CREATE INDEX idx_name_nocase ON taxa(name COLLATE NOCASE);")

    print("Building FTS5 full-text search index...", flush=True)
    conn.execute(
        """
        CREATE VIRTUAL TABLE taxa_fts USING fts5(
            name,
            common_name,
            content='taxa',
            content_rowid='taxid',
            tokenize='unicode61'
        );
        """
    )
    conn.execute("INSERT INTO taxa_fts(taxa_fts) VALUES('rebuild');")
    conn.execute("ANALYZE;")
    conn.commit()
    conn.close()

    size_mb = DB_PATH.stat().st_size / (1024 * 1024)
    print(f"Done! Built {DB_PATH} ({size_mb:.2f} MB) in {time.time() - t0:.2f}s.", flush=True)


if __name__ == "__main__":
    main()
