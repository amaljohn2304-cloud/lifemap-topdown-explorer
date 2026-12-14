#!/usr/bin/env python3
"""Lightweight HTTP + SQLite API server for the Top-Down Lifemap Hierarchy Viewer."""

import argparse
import json
import random
import re
import sqlite3
import threading
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import dna_service

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "taxonomy.db"

_thread_local = threading.local()


def get_db() -> sqlite3.Connection:
    conn = getattr(_thread_local, "conn", None)
    if conn is None:
        conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        _thread_local.conn = conn
    return conn


def row_to_dict(row: sqlite3.Row) -> dict:
    return {
        "taxid": row["taxid"],
        "parent_taxid": row["parent_taxid"],
        "name": row["name"],
        "rank": row["rank"],
        "common_name": row["common_name"],
        "child_count": row["child_count"],
        "depth": row["depth"],
        "age_mya": row["age_mya"],
    }


def query_node_with_children(taxid: int, offset: int = 0, limit: int = 60) -> dict | None:
    db = get_db()
    row = db.execute("SELECT * FROM taxa WHERE taxid = ?", (taxid,)).fetchone()
    if row is None:
        return None
    node = row_to_dict(row)
    children_rows = db.execute(
        """
        SELECT * FROM taxa
        WHERE parent_taxid = ?
        ORDER BY name ASC, taxid ASC
        LIMIT ? OFFSET ?
        """,
        (taxid, limit, offset),
    ).fetchall()
    children = [row_to_dict(r) for r in children_rows]
    return {
        "node": node,
        "children": children,
        "offset": offset,
        "limit": limit,
        "has_more": offset + len(children) < node["child_count"],
    }


def query_search(raw_q: str, limit: int = 25) -> list[dict]:
    q = raw_q.strip()
    if not q:
        return []
    db = get_db()
    results: list[dict] = []
    seen: set[int] = set()

    def add_row(r: sqlite3.Row) -> None:
        tid = r["taxid"]
        if tid not in seen:
            seen.add(tid)
            results.append(row_to_dict(r))

    # 1. Exact taxid match
    if q.isdigit():
        r = db.execute("SELECT * FROM taxa WHERE taxid = ?", (int(q),)).fetchone()
        if r is not None:
            add_row(r)

    # 2. Exact scientific name match (case-insensitive)
    for r in db.execute(
        "SELECT * FROM taxa WHERE name = ? COLLATE NOCASE ORDER BY child_count DESC, depth ASC LIMIT ?",
        (q, limit),
    ):
        add_row(r)

    tokens = re.findall(r"[\w-]+", q, flags=re.UNICODE)

    # 3. Exact / leading common name match via FTS5
    if len(results) < limit and tokens:
        q_lower = q.lower()
        fts_common = " AND ".join(f'common_name : "{t}"' for t in tokens)
        try:
            for r in db.execute(
                """
                SELECT t.*
                FROM taxa_fts f
                JOIN taxa t ON t.taxid = f.rowid
                WHERE taxa_fts MATCH ?
                ORDER BY
                    CASE
                        WHEN lower(t.common_name) = ? THEN 0
                        WHEN lower(t.common_name) LIKE ? THEN 1
                        ELSE 2
                    END,
                    bm25(taxa_fts),
                    t.child_count DESC
                LIMIT ?
                """,
                (fts_common, q_lower, f"{q_lower},%", limit),
            ):
                add_row(r)
                if len(results) >= limit:
                    break
        except sqlite3.OperationalError:
            pass

    # 4. Prefix scientific name match
    if len(results) < limit:
        escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        for r in db.execute(
            """
            SELECT * FROM taxa
            WHERE name LIKE ? ESCAPE '\\' COLLATE NOCASE
            ORDER BY child_count DESC, depth ASC, length(name) ASC
            LIMIT ?
            """,
            (f"{escaped}%", limit),
        ):
            add_row(r)
            if len(results) >= limit:
                break

    # 5. FTS5 prefix match across scientific & common names
    if len(results) < limit and tokens:
        fts_query = " AND ".join(f'"{t}"*' for t in tokens)
        try:
            for r in db.execute(
                """
                SELECT t.*
                FROM taxa_fts f
                JOIN taxa t ON t.taxid = f.rowid
                WHERE taxa_fts MATCH ?
                ORDER BY bm25(taxa_fts), t.child_count DESC, t.depth ASC
                LIMIT ?
                """,
                (fts_query, limit * 2),
            ):
                add_row(r)
                if len(results) >= limit:
                    break
        except sqlite3.OperationalError:
            pass

    return results[:limit]


def query_ancestry(taxids: list[int]) -> dict:
    db = get_db()
    unique_taxids: list[int] = []
    seen_sel: set[int] = set()
    for tid in taxids:
        if tid not in seen_sel:
            row = db.execute("SELECT * FROM taxa WHERE taxid = ?", (tid,)).fetchone()
            if row is not None:
                seen_sel.add(tid)
                unique_taxids.append(tid)

    if not unique_taxids:
        return {
            "selected": [],
            "mrca": None,
            "full_intersection": [],
            "partial_intersections": [],
            "tree": None,
        }

    node_cache: dict[int, dict] = {}
    hit_map: dict[int, list[int]] = {}
    lineages: dict[int, list[int]] = {}

    def fetch_node(tid: int) -> dict:
        if tid not in node_cache:
            r = db.execute("SELECT * FROM taxa WHERE taxid = ?", (tid,)).fetchone()
            node_cache[tid] = row_to_dict(r)
        return node_cache[tid]

    # Walk from each selected taxid up to root (0)
    for sel_tid in unique_taxids:
        chain: list[int] = []
        curr: int | None = sel_tid
        guard = 0
        while curr is not None and guard < 128:
            guard += 1
            n = fetch_node(curr)
            chain.append(curr)
            hit_map.setdefault(curr, []).append(sel_tid)
            curr = n["parent_taxid"]
        chain.reverse()
        lineages[sel_tid] = chain

    n_selected = len(unique_taxids)

    # Build induced tree nodes
    tree_nodes: dict[int, dict] = {}
    for tid, data in node_cache.items():
        hits = hit_map.get(tid, [])
        tree_nodes[tid] = {
            **data,
            "hit_count": len(hits),
            "hit_taxids": hits,
            "is_selected": tid in seen_sel,
            "is_mrca": False,
            "children": [],
        }

    for tid, node in tree_nodes.items():
        pid = node["parent_taxid"]
        if pid is not None and pid in tree_nodes:
            tree_nodes[pid]["children"].append(node)

    for node in tree_nodes.values():
        if len(node["children"]) > 1:
            node["children"].sort(key=lambda c: (-c["hit_count"], c["name"], c["taxid"]))

    # Full intersection (hit_count == n_selected), ordered root -> deepest
    full_intersection = sorted(
        [n for n in tree_nodes.values() if n["hit_count"] == n_selected],
        key=lambda n: n["depth"],
    )
    mrca = full_intersection[-1] if full_intersection else None
    if mrca is not None:
        mrca["is_mrca"] = True

    # Partial intersections (2 <= hit_count < n_selected)
    partial_intersections = sorted(
        [n for n in tree_nodes.values() if 2 <= n["hit_count"] < n_selected],
        key=lambda n: (-n["hit_count"], -n["depth"], n["name"]),
    )

    def summarize(n: dict) -> dict:
        return {
            "taxid": n["taxid"],
            "name": n["name"],
            "rank": n["rank"],
            "common_name": n["common_name"],
            "depth": n["depth"],
            "child_count": n["child_count"],
            "age_mya": n.get("age_mya"),
            "hit_count": n["hit_count"],
            "hit_taxids": n["hit_taxids"],
            "is_selected": n["is_selected"],
            "is_mrca": n["is_mrca"],
        }

    selected_info = []
    for sel_tid in unique_taxids:
        info = summarize(tree_nodes[sel_tid])
        info["lineage_taxids"] = lineages[sel_tid]
        selected_info.append(info)

    def find_effective_mya(lineage_ids: list[int]) -> tuple[float | None, bool, str | None]:
        for idx, tid in enumerate(reversed(lineage_ids)):
            age = tree_nodes[tid].get("age_mya")
            if age is not None:
                return age, idx == 0, tree_nodes[tid]["name"]
        return None, False, None

    overall_mya, overall_exact, overall_mya_src = (
        find_effective_mya(lineages[unique_taxids[0]][: mrca["depth"] + 1]) if mrca else (None, False, None)
    )
    overall_steps = []
    if mrca is not None:
        for tid in unique_taxids:
            n_info = tree_nodes[tid]
            overall_steps.append(
                {
                    "taxid": tid,
                    "name": n_info["name"],
                    "is_leaf": n_info["child_count"] == 0,
                    "steps": max(0, n_info["depth"] - mrca["depth"]),
                }
            )

    pairwise = []
    for i in range(len(unique_taxids)):
        for j in range(i + 1, len(unique_taxids)):
            if len(pairwise) >= 45:
                break
            ta, tb = unique_taxids[i], unique_taxids[j]
            la, lb = lineages[ta], lineages[tb]
            common_len = 0
            for xa, xb in zip(la, lb):
                if xa == xb:
                    common_len += 1
                else:
                    break
            pmrca_id = la[common_len - 1]
            pmrca = tree_nodes[pmrca_id]
            na, nb = tree_nodes[ta], tree_nodes[tb]
            steps_a = len(la) - common_len
            steps_b = len(lb) - common_len
            union_cnt = len(set(la) | set(lb))
            shared_cnt = common_len
            sim_pct = round(100.0 * shared_cnt / union_cnt, 2) if union_cnt else 0.0
            eff_mya, eff_exact, eff_src = find_effective_mya(la[:common_len])
            pairwise.append(
                {
                    "taxid_a": ta,
                    "name_a": na["name"],
                    "is_leaf_a": na["child_count"] == 0,
                    "taxid_b": tb,
                    "name_b": nb["name"],
                    "is_leaf_b": nb["child_count"] == 0,
                    "mrca_taxid": pmrca_id,
                    "mrca_name": pmrca["name"],
                    "mrca_rank": pmrca["rank"],
                    "mrca_age_mya": pmrca.get("age_mya"),
                    "effective_mya": eff_mya,
                    "effective_mya_exact": eff_exact,
                    "effective_mya_source": eff_src,
                    "total_evolutionary_myr": round(2.0 * eff_mya, 1) if eff_mya is not None else None,
                    "steps_a": steps_a,
                    "steps_b": steps_b,
                    "total_steps": steps_a + steps_b,
                    "shared_ancestors": shared_cnt,
                    "union_ancestors": union_cnt,
                    "taxonomic_similarity_pct": sim_pct,
                }
            )

    jaccard_all = round(100.0 * len(full_intersection) / len(tree_nodes), 2) if tree_nodes else 0.0

    return {
        "selected": selected_info,
        "mrca": summarize(mrca) if mrca else None,
        "full_intersection": [summarize(n) for n in full_intersection],
        "partial_intersections": [summarize(n) for n in partial_intersections],
        "relatedness": {
            "overall": {
                "effective_mya": overall_mya,
                "effective_mya_exact": overall_exact,
                "effective_mya_source": overall_mya_src,
                "total_evolutionary_myr": round(2.0 * overall_mya, 1) if overall_mya is not None else None,
                "jaccard_similarity_pct": jaccard_all,
                "steps_to_mrca": overall_steps,
            },
            "pairs": pairwise,
        },
        "tree": tree_nodes.get(0),
    }


def query_dna_compare(taxids: list[int]) -> dict:
    db = get_db()
    leaves: list[dict] = []
    non_leaves: list[dict] = []
    seen: set[int] = set()
    for tid in taxids:
        if tid in seen:
            continue
        row = db.execute("SELECT * FROM taxa WHERE taxid = ?", (tid,)).fetchone()
        if row is None:
            continue
        seen.add(tid)
        d = row_to_dict(row)
        if d["child_count"] == 0:
            leaves.append(d)
        else:
            non_leaves.append({"taxid": d["taxid"], "name": d["name"], "child_count": d["child_count"]})

    # Cap leaves for DNA MSA/pairwise to 8 to avoid hammering NCBI
    leaves = leaves[:8]

    # Collect ancestor lineages & ages for genetic code selection and substitution rate
    node_cache: dict[int, dict] = {}
    lineages_list: dict[int, list[int]] = {}
    lineages_set: dict[int, set[int]] = {}
    for lf in leaves:
        chain: list[int] = []
        curr: int | None = lf["taxid"]
        guard = 0
        while curr is not None and guard < 128:
            guard += 1
            if curr not in node_cache:
                r = db.execute("SELECT * FROM taxa WHERE taxid = ?", (curr,)).fetchone()
                if r is None:
                    break
                node_cache[curr] = row_to_dict(r)
            chain.append(curr)
            curr = node_cache[curr]["parent_taxid"]
        chain.reverse()
        lineages_list[lf["taxid"]] = chain
        lineages_set[lf["taxid"]] = set(chain)

    def pair_effective_mya(ta: int, tb: int) -> float | None:
        la, lb = lineages_list.get(ta, []), lineages_list.get(tb, [])
        common_len = 0
        for xa, xb in zip(la, lb):
            if xa == xb:
                common_len += 1
            else:
                break
        for tid in reversed(la[:common_len]):
            age = node_cache[tid].get("age_mya")
            if age is not None:
                return age
        return None

    seqs_by_taxid = dna_service.prefetch_leaf_markers(leaves, lineages_set) if len(leaves) >= 2 else {}

    comparisons = []
    for i in range(len(leaves)):
        for j in range(i + 1, len(leaves)):
            la_n, lb_n = leaves[i], leaves[j]
            eff_mya = pair_effective_mya(la_n["taxid"], lb_n["taxid"])
            comparisons.append(
                dna_service.compare_leaf_pair(la_n, lb_n, seqs_by_taxid, lineages_set, eff_mya)
            )

    nj_analysis = dna_service.build_nj_analysis(leaves, seqs_by_taxid, comparisons) if len(leaves) >= 2 else None

    return {
        "leaves": [{"taxid": l["taxid"], "name": l["name"]} for l in leaves],
        "non_leaves": non_leaves,
        "comparisons": comparisons,
        "nj_analysis": nj_analysis,
    }


def sample_end_leaves(root_taxid: int, limit: int = 16) -> list[dict]:
    """Return diverse terminal leaf descendants (child_count = 0) under root_taxid."""
    db = get_db()
    root = db.execute("SELECT * FROM taxa WHERE taxid = ?", (root_taxid,)).fetchone()
    if root is None or root["child_count"] == 0:
        return []

    total_ch = root["child_count"]
    if total_ch <= limit:
        frontier = [
            row_to_dict(r)
            for r in db.execute(
                "SELECT * FROM taxa WHERE parent_taxid = ? ORDER BY name ASC, taxid ASC",
                (root_taxid,),
            )
        ]
    else:
        offsets = sorted(random.sample(range(total_ch), limit))
        frontier = []
        for off in offsets:
            r = db.execute(
                "SELECT * FROM taxa WHERE parent_taxid = ? ORDER BY name ASC, taxid ASC LIMIT 1 OFFSET ?",
                (root_taxid, off),
            ).fetchone()
            if r is not None:
                frontier.append(row_to_dict(r))

    random.shuffle(frontier)
    leaves: list[dict] = []
    seen: set[int] = set()

    # Round-robin random dives across branches so even 2-branch clades get diverse random leaves
    max_attempts = max(limit * 4, len(frontier) * 2)
    for attempt in range(max_attempts):
        if len(leaves) >= limit:
            break
        curr: dict | None = frontier[attempt % len(frontier)]
        steps = 0
        while curr is not None and curr["child_count"] > 0 and steps < 50:
            steps += 1
            ch_count = curr["child_count"]
            off = random.randrange(ch_count) if ch_count > 1 else 0
            nxt = db.execute(
                "SELECT * FROM taxa WHERE parent_taxid = ? LIMIT 1 OFFSET ?",
                (curr["taxid"], off),
            ).fetchone()
            curr = row_to_dict(nxt) if nxt is not None else None
        if curr is not None and curr["child_count"] == 0 and curr["taxid"] not in seen:
            seen.add(curr["taxid"])
            leaves.append(curr)

    # Fallback bounded randomized BFS if the subtree has very few leaves total
    if len(leaves) < limit:
        queue = list(frontier)
        visited = {root_taxid}
        while queue and len(leaves) < limit and len(visited) < 400:
            node = queue.pop(0)
            if node["child_count"] == 0:
                if node["taxid"] not in seen:
                    seen.add(node["taxid"])
                    leaves.append(node)
                continue
            if node["taxid"] in visited:
                continue
            visited.add(node["taxid"])
            ch_rows = [
                row_to_dict(r)
                for r in db.execute(
                    "SELECT * FROM taxa WHERE parent_taxid = ? LIMIT 50",
                    (node["taxid"],),
                )
            ]
            random.shuffle(ch_rows)
            for d in ch_rows:
                if d["child_count"] == 0:
                    if d["taxid"] not in seen:
                        seen.add(d["taxid"])
                        leaves.append(d)
                        if len(leaves) >= limit:
                            break
                else:
                    queue.append(d)

    random.shuffle(leaves)
    return leaves[:limit]


def query_node_context(
    taxid: int,
    children_limit: int = 80,
    siblings_limit: int = 80,
    leaves_limit: int = 16,
) -> dict | None:
    db = get_db()
    row = db.execute("SELECT * FROM taxa WHERE taxid = ?", (taxid,)).fetchone()
    if row is None:
        return None
    node = row_to_dict(row)

    children = [
        row_to_dict(r)
        for r in db.execute(
            "SELECT * FROM taxa WHERE parent_taxid = ? ORDER BY name ASC, taxid ASC LIMIT ?",
            (taxid, children_limit),
        )
    ]

    ancestors: list[dict] = []
    curr_pid = node["parent_taxid"]
    guard = 0
    while curr_pid is not None and guard < 128:
        guard += 1
        prow = db.execute("SELECT * FROM taxa WHERE taxid = ?", (curr_pid,)).fetchone()
        if prow is None:
            break
        pdict = row_to_dict(prow)
        ancestors.append(pdict)
        curr_pid = pdict["parent_taxid"]
    ancestors.reverse()

    parent = ancestors[-1] if ancestors else None
    siblings: list[dict] = []
    siblings_total = 0
    if parent is not None:
        siblings_total = max(0, parent["child_count"] - 1)
        siblings = [
            row_to_dict(r)
            for r in db.execute(
                "SELECT * FROM taxa WHERE parent_taxid = ? AND taxid != ? ORDER BY name ASC, taxid ASC LIMIT ?",
                (parent["taxid"], taxid, siblings_limit),
            )
        ]

    leaves = sample_end_leaves(taxid, leaves_limit)

    return {
        "node": node,
        "children": children,
        "children_total": node["child_count"],
        "leaves": leaves,
        "parent": parent,
        "ancestors": ancestors,
        "siblings": siblings,
        "siblings_total": siblings_total,
    }


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(BASE_DIR), **kwargs)

    def log_message(self, format: str, *args) -> None:
        # Keep console output concise
        pass

    def send_json(self, payload: dict | list, status: int = HTTPStatus.OK) -> None:
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/node":
            qs = parse_qs(parsed.query)
            try:
                taxid = int(qs.get("taxid", ["0"])[0])
                offset = max(0, int(qs.get("offset", ["0"])[0]))
                limit = min(200, max(1, int(qs.get("limit", ["60"])[0])))
            except ValueError:
                self.send_json({"error": "Invalid integer parameter"}, HTTPStatus.BAD_REQUEST)
                return
            data = query_node_with_children(taxid, offset, limit)
            if data is None:
                self.send_json({"error": f"Taxid {taxid} not found"}, HTTPStatus.NOT_FOUND)
                return
            self.send_json(data)
            return

        if parsed.path == "/api/node-context":
            qs = parse_qs(parsed.query)
            try:
                taxid = int(qs.get("taxid", ["0"])[0])
                children_limit = min(200, max(1, int(qs.get("children_limit", ["80"])[0])))
                siblings_limit = min(200, max(1, int(qs.get("siblings_limit", ["80"])[0])))
                leaves_limit = min(50, max(1, int(qs.get("leaves_limit", ["16"])[0])))
            except ValueError:
                self.send_json({"error": "Invalid integer parameter"}, HTTPStatus.BAD_REQUEST)
                return
            data = query_node_context(taxid, children_limit, siblings_limit, leaves_limit)
            if data is None:
                self.send_json({"error": f"Taxid {taxid} not found"}, HTTPStatus.NOT_FOUND)
                return
            self.send_json(data)
            return

        if parsed.path == "/api/leaves":
            qs = parse_qs(parsed.query)
            try:
                taxid = int(qs.get("taxid", ["0"])[0])
                limit = min(50, max(1, int(qs.get("limit", ["16"])[0])))
            except ValueError:
                self.send_json({"error": "Invalid integer parameter"}, HTTPStatus.BAD_REQUEST)
                return
            self.send_json({"leaves": sample_end_leaves(taxid, limit)})
            return

        if parsed.path == "/api/search":
            qs = parse_qs(parsed.query)
            q = qs.get("q", [""])[0]
            try:
                limit = min(50, max(1, int(qs.get("limit", ["25"])[0])))
            except ValueError:
                limit = 25
            self.send_json({"results": query_search(q, limit)})
            return

        if parsed.path == "/api/ancestry":
            qs = parse_qs(parsed.query)
            raw = qs.get("taxids", [""])[0]
            taxids: list[int] = []
            for part in raw.split(","):
                part = part.strip()
                if part.isdigit():
                    taxids.append(int(part))
            self.send_json(query_ancestry(taxids))
            return

        if parsed.path == "/api/dna-compare":
            qs = parse_qs(parsed.query)
            raw = qs.get("taxids", [""])[0]
            taxids = []
            for part in raw.split(","):
                part = part.strip()
                if part.isdigit():
                    taxids.append(int(part))
            self.send_json(query_dna_compare(taxids))
            return

        if parsed.path == "/":
            self.path = "/index.html"
        super().do_GET()


def main() -> None:
    parser = argparse.ArgumentParser(description="Top-Down Lifemap Hierarchy Server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()

    if not DB_PATH.exists():
        raise SystemExit(f"Missing {DB_PATH}. Run build_db.py first.")

    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"Serving Lifemap Top-Down Hierarchy at http://{args.host}:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down.", flush=True)
        server.shutdown()


if __name__ == "__main__":
    main()
