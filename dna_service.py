#!/usr/bin/env python3
"""On-demand NCBI marker DNA retrieval, multi-locus alignment, protein translation, K2P/JC69, MSA & NJ tree."""

import json
import math
import re
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DNA_CACHE_DB = BASE_DIR / "dna_cache.db"

_cache_lock = threading.Lock()
_ncbi_sem = threading.Semaphore(3)
_MISS_TTL_SECONDS = 86400

# Standard Genetic Code (NCBI Table 1)
_STD_CODE = {
    "TTT": "F", "TTC": "F", "TTA": "L", "TTG": "L", "TCT": "S", "TCC": "S", "TCA": "S", "TCG": "S",
    "TAT": "Y", "TAC": "Y", "TAA": "*", "TAG": "*", "TGT": "C", "TGC": "C", "TGA": "*", "TGG": "W",
    "CTT": "L", "CTC": "L", "CTA": "L", "CTG": "L", "CCT": "P", "CCC": "P", "CCA": "P", "CCG": "P",
    "CAT": "H", "CAC": "H", "CAA": "Q", "CAG": "Q", "CGT": "R", "CGC": "R", "CGA": "R", "CGG": "R",
    "ATT": "I", "ATC": "I", "ATA": "I", "ATG": "M", "ACT": "T", "ACC": "T", "ACA": "T", "ACG": "T",
    "AAT": "N", "AAC": "N", "AAA": "K", "AAG": "K", "AGT": "S", "AGC": "S", "AGA": "R", "AGG": "R",
    "GTT": "V", "GTC": "V", "GTA": "V", "GTG": "V", "GCT": "A", "GCC": "A", "GCA": "A", "GCG": "A",
    "GAT": "D", "GAC": "D", "GAA": "E", "GAG": "E", "GGT": "G", "GGC": "G", "GGA": "G", "GGG": "G",
}

# Vertebrate Mitochondrial Code (NCBI Table 2)
_VERT_MT_CODE = {
    **_STD_CODE,
    "TGA": "W",
    "ATA": "M",
    "AGA": "*",
    "AGG": "*",
}

# Invertebrate Mitochondrial Code (NCBI Table 5)
_INV_MT_CODE = {
    **_STD_CODE,
    "TGA": "W",
    "ATA": "M",
    "AGA": "S",
    "AGG": "S",
}

# Compact BLOSUM62 matrix for the 20 standard amino acids
_AA_ORDER = "ARNDCQEGHILKMFPSTWYV"
_BLOSUM62_ROWS = [
    [ 4,-1,-2,-2, 0,-1,-1, 0,-2,-1,-1,-1,-1,-2,-1, 1, 0,-3,-2, 0],
    [-1, 5, 0,-2,-3, 1, 0,-2, 0,-3,-2, 2,-1,-3,-2,-1,-1,-3,-2,-3],
    [-2, 0, 6, 1,-3, 0, 0, 0, 1,-3,-3, 0,-2,-3,-2, 1, 0,-4,-2,-3],
    [-2,-2, 1, 6,-3, 0, 2,-1,-1,-3,-4,-1,-3,-3,-1, 0,-1,-4,-3,-3],
    [ 0,-3,-3,-3, 9,-3,-4,-3,-3,-1,-1,-3,-1,-2,-3,-1,-1,-2,-2,-1],
    [-1, 1, 0, 0,-3, 5, 2,-2, 0,-3,-2, 1, 0,-3,-1, 0,-1,-2,-1,-2],
    [-1, 0, 0, 2,-4, 2, 5,-2, 0,-3,-3, 1,-2,-3,-1, 0,-1,-3,-2,-2],
    [ 0,-2, 0,-1,-3,-2,-2, 6,-2,-4,-4,-2,-3,-3,-2, 0,-2,-2,-3,-3],
    [-2, 0, 1,-1,-3, 0, 0,-2, 8,-3,-3,-1,-2,-1,-2,-1,-2,-2, 2,-3],
    [-1,-3,-3,-3,-1,-3,-3,-4,-3, 4, 2,-3, 1, 0,-3,-2,-1,-3,-1, 3],
    [-1,-2,-3,-4,-1,-2,-3,-4,-3, 2, 4,-2, 2, 0,-3,-2,-1,-2,-1, 1],
    [-1, 2, 0,-1,-3, 1, 1,-2,-1,-3,-2, 5,-1,-3,-1, 0,-1,-3,-2,-2],
    [-1,-1,-2,-3,-1, 0,-2,-3,-2, 1, 2,-1, 5, 0,-2,-1,-1,-1,-1, 1],
    [-2,-3,-3,-3,-2,-3,-3,-3,-1, 0, 0,-3, 0, 6,-4,-2,-2, 1, 3,-1],
    [-1,-2,-2,-1,-3,-1,-1,-2,-2,-3,-3,-1,-2,-4, 7,-1,-1,-4,-3,-2],
    [ 1,-1, 1, 0,-1, 0, 0, 0,-1,-2,-2, 0,-1,-2,-1, 4, 1,-3,-2,-2],
    [ 0,-1, 0,-1,-1,-1,-1,-2,-2,-1,-1,-1,-1,-2,-1, 1, 5,-2,-2, 0],
    [-3,-3,-4,-4,-2,-2,-3,-2,-2,-3,-2,-3,-1, 1,-4,-3,-2,11, 2,-3],
    [-2,-2,-2,-3,-2,-1,-2,-3, 2,-1,-1,-2,-1, 3,-3,-2,-2, 2, 7,-1],
    [ 0,-3,-3,-3,-1,-2,-2,-3,-3, 3, 1,-2, 1,-1,-2,-2, 0,-3,-1, 4],
]
_BLOSUM62: dict[tuple[str, str], int] = {
    (_AA_ORDER[i], _AA_ORDER[j]): _BLOSUM62_ROWS[i][j]
    for i in range(20)
    for j in range(20)
}

MARKERS = [
    {
        "id": "COX1",
        "label": "COX1 / COI (mtDNA)",
        "query": '(COX1[Gene] OR COI[Gene] OR "cytochrome c oxidase subunit I"[Title] OR "cytochrome oxidase subunit 1"[Title])',
        "slen": "400:1800[SLEN]",
        "ft_genes": {"COX1", "COI", "CO1", "MT-CO1"},
        "ft_products": ("cytochrome c oxidase subunit i", "cytochrome oxidase subunit i", "cytochrome oxidase subunit 1"),
        "allow_mitogenome": True,
        "is_coding": True,
        "is_mito": True,
        "scope": "eukaryota",
    },
    {
        "id": "CYTB",
        "label": "CYTB (mtDNA)",
        "query": '(CYTB[Gene] OR COB[Gene] OR "cytochrome b"[Title])',
        "slen": "350:1500[SLEN]",
        "ft_genes": {"CYTB", "COB", "MT-CYB"},
        "ft_products": ("cytochrome b",),
        "allow_mitogenome": True,
        "is_coding": True,
        "is_mito": True,
        "scope": "eukaryota",
    },
    {
        "id": "16S",
        "label": "16S rRNA",
        "query": '("16S ribosomal RNA"[Title] OR "16S rRNA"[Title] OR rrn16[Gene])',
        "slen": "350:1900[SLEN]",
        "ft_genes": {"rrn16", "16S"},
        "ft_products": ("16s ribosomal rna",),
        "allow_mitogenome": True,
        "is_coding": False,
        "is_mito": True,
        "scope": "all",
    },
    {
        "id": "RAG1",
        "label": "RAG1 (Nuclear)",
        "query": "(RAG1[Gene])",
        "slen": "350:3000[SLEN]",
        "ft_genes": set(),
        "ft_products": (),
        "allow_mitogenome": False,
        "is_coding": True,
        "is_mito": False,
        "scope": "vertebrata",
    },
    {
        "id": "18S",
        "label": "18S rRNA",
        "query": '("18S ribosomal RNA"[Title] OR "18S rRNA"[Title] OR "small subunit ribosomal RNA"[Title])',
        "slen": "350:2200[SLEN]",
        "ft_genes": set(),
        "ft_products": (),
        "allow_mitogenome": False,
        "is_coding": False,
        "is_mito": False,
        "scope": "eukaryota",
    },
    {
        "id": "28S",
        "label": "28S rRNA",
        "query": '("28S ribosomal RNA"[Title] OR "28S rRNA"[Title] OR "large subunit ribosomal RNA"[Title])',
        "slen": "350:2400[SLEN]",
        "ft_genes": set(),
        "ft_products": (),
        "allow_mitogenome": False,
        "is_coding": False,
        "is_mito": False,
        "scope": "eukaryota",
    },
    {
        "id": "rbcL",
        "label": "rbcL (Chloroplast)",
        "query": "(rbcL[Gene] OR RBCL[Gene])",
        "slen": "350:1600[SLEN]",
        "ft_genes": {"rbcL"},
        "ft_products": (),
        "allow_mitogenome": False,
        "is_coding": True,
        "is_mito": False,
        "scope": "plants",
    },
    {
        "id": "ITS",
        "label": "ITS",
        "query": '("internal transcribed spacer"[Title] OR ITS1[Title])',
        "slen": "250:1400[SLEN]",
        "ft_genes": set(),
        "ft_products": (),
        "allow_mitogenome": False,
        "is_coding": False,
        "is_mito": False,
        "scope": "eukaryota",
    },
]


def _marker_applicable(marker_cfg: dict, lineage_set: set[int]) -> bool:
    scope = marker_cfg["scope"]
    if scope == "all":
        return True
    if scope == "vertebrata":
        return 7742 in lineage_set
    if scope == "plants":
        return 33090 in lineage_set or (2759 in lineage_set and 33208 not in lineage_set and 4751 not in lineage_set)
    if scope == "eukaryota":
        return 2759 in lineage_set
    return True


def _get_codon_table(marker_cfg: dict, lineage_set: set[int]) -> dict[str, str]:
    if not marker_cfg.get("is_mito"):
        return _STD_CODE
    if 7742 in lineage_set:
        return _VERT_MT_CODE
    if 33208 in lineage_set:
        return _INV_MT_CODE
    return _STD_CODE


def _get_cache_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DNA_CACHE_DB, timeout=15, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS marker_cache (
            taxid INTEGER NOT NULL,
            marker TEXT NOT NULL,
            status TEXT NOT NULL,
            accession TEXT,
            title TEXT,
            seq TEXT,
            fetched_at INTEGER NOT NULL,
            PRIMARY KEY (taxid, marker)
        );
        """
    )
    return conn


def _http_get_text(url: str, timeout: float = 12.0) -> str:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "LifemapTopDownViewer/1.0 (mailto:local@localhost)"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def _esearch_nuccore(term: str, retmax: int = 1) -> list[str]:
    url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?" + urllib.parse.urlencode(
        {
            "db": "nuccore",
            "term": term,
            "retmax": retmax,
            "retmode": "json",
            "sort": "relevance",
        }
    )
    with _ncbi_sem:
        data = json.loads(_http_get_text(url))
    return data.get("esearchresult", {}).get("idlist", [])


def _parse_fasta(fasta_text: str) -> tuple[str, str, str]:
    lines = [ln.strip() for ln in fasta_text.splitlines() if ln.strip()]
    if not lines:
        return "", "", ""
    header = lines[0].lstrip(">")
    parts = header.split(None, 1)
    acc = parts[0] if parts else ""
    title = parts[1] if len(parts) > 1 else header
    seq = re.sub(r"[^ACGTNacgtn]", "", "".join(lines[1:])).upper()
    return acc, title, seq[:1600]


def _extract_feature_range(ft_text: str, ft_genes: set[str], ft_products: tuple[str, ...]) -> tuple[int, int, bool] | None:
    """Parse NCBI feature table text to find (start, stop, is_minus_strand) for a target gene."""
    curr_start = None
    curr_stop = None
    curr_type = ""
    curr_minus = False

    def match_qual(key: str, val: str) -> bool:
        if key == "gene" and val.upper() in {g.upper() for g in ft_genes}:
            return True
        if key == "product":
            vlow = val.lower()
            if any(p in vlow for p in ft_products):
                return True
        return False

    for line in ft_text.splitlines():
        if line.startswith(">Feature"):
            continue
        if not line.startswith("\t"):
            cols = line.split("\t")
            if len(cols) >= 3 and cols[0].lstrip("<>").isdigit() and cols[1].lstrip("<>").isdigit():
                s = int(cols[0].lstrip("<>"))
                e = int(cols[1].lstrip("<>"))
                curr_minus = s > e
                curr_start, curr_stop = min(s, e), max(s, e)
                curr_type = cols[2].strip()
            else:
                curr_start = None
        elif curr_start is not None and curr_type in ("gene", "CDS", "rRNA"):
            qparts = line.strip().split("\t", 1)
            if len(qparts) == 2 and match_qual(qparts[0].strip(), qparts[1].strip()):
                if 250 <= (curr_stop - curr_start + 1) <= 3000:
                    return curr_start, curr_stop, curr_minus
    return None


def _fetch_marker_from_ncbi(taxid: int, marker_cfg: dict) -> dict | None:
    if marker_cfg.get("allow_mitogenome"):
        mito_ids = _esearch_nuccore(
            f"txid{taxid}[Organism] AND mitochondrion[Filter] AND 10000:25000[SLEN]",
            retmax=1,
        )
        if mito_ids:
            gid = mito_ids[0]
            with _ncbi_sem:
                ft = _http_get_text(
                    f"https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?db=nuccore&id={gid}&rettype=ft&retmode=text"
                )
            rng = _extract_feature_range(ft, marker_cfg["ft_genes"], marker_cfg["ft_products"])
            if rng is not None:
                s, e, is_minus = rng
                strand_param = "&strand=2" if is_minus else ""
                with _ncbi_sem:
                    fasta = _http_get_text(
                        f"https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?db=nuccore&id={gid}&seq_start={s}&seq_stop={e}{strand_param}&rettype=fasta&retmode=text"
                    )
                acc, title, seq = _parse_fasta(fasta)
                if len(seq) >= 200:
                    return {"accession": acc, "title": f"{marker_cfg['id']} from {title}", "seq": seq}

    if marker_cfg["id"] == "COX1":
        terms = [
            f'txid{taxid}[Organism] AND {marker_cfg["query"]} AND 580:750[SLEN]',
            f'txid{taxid}[Organism] AND {marker_cfg["query"]} AND {marker_cfg["slen"]}',
        ]
    else:
        terms = [f'txid{taxid}[Organism] AND {marker_cfg["query"]} AND {marker_cfg["slen"]}']

    for term in terms:
        ids = _esearch_nuccore(term, retmax=1)
        if ids:
            with _ncbi_sem:
                fasta = _http_get_text(
                    f"https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?db=nuccore&id={ids[0]}&rettype=fasta&retmode=text"
                )
            acc, title, seq = _parse_fasta(fasta)
            if len(seq) >= 200:
                return {"accession": acc, "title": title, "seq": seq}

    return None


def get_marker_sequence(taxid: int, marker_cfg: dict) -> dict | None:
    marker_id = marker_cfg["id"]
    now = int(time.time())
    with _cache_lock:
        conn = _get_cache_conn()
        try:
            row = conn.execute(
                "SELECT * FROM marker_cache WHERE taxid = ? AND marker = ?",
                (taxid, marker_id),
            ).fetchone()
            if row is not None:
                if row["status"] == "ok" and row["seq"]:
                    return {"accession": row["accession"], "title": row["title"], "seq": row["seq"]}
                if row["status"] == "miss" and (now - row["fetched_at"]) < _MISS_TTL_SECONDS:
                    return None
        finally:
            conn.close()

    try:
        result = _fetch_marker_from_ncbi(taxid, marker_cfg)
    except Exception:
        return None

    with _cache_lock:
        conn = _get_cache_conn()
        try:
            if result is not None:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO marker_cache (taxid, marker, status, accession, title, seq, fetched_at)
                    VALUES (?, ?, 'ok', ?, ?, ?, ?)
                    """,
                    (taxid, marker_id, result["accession"], result["title"], result["seq"], now),
                )
            else:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO marker_cache (taxid, marker, status, accession, title, seq, fetched_at)
                    VALUES (?, ?, 'miss', NULL, NULL, NULL, ?)
                    """,
                    (taxid, marker_id, now),
                )
            conn.commit()
        finally:
            conn.close()

    return result


def _revcomp(seq: str) -> str:
    return seq.translate(str.maketrans("ACGTNacgtn", "TGCANtgcan"))[::-1]


def _smith_waterman_dna(a: str, b: str) -> tuple[int, str, str]:
    """Local Smith-Waterman DNA alignment (+2 match, -1 mismatch, -2 gap) returning (score, aln_a, aln_b)."""
    n, m = len(a), len(b)
    prev = [0] * (m + 1)
    best_score = 0
    best_pos = (0, 0)
    trace = [bytearray(m + 1) for _ in range(n + 1)]

    for i in range(1, n + 1):
        ai = a[i - 1]
        curr = [0] * (m + 1)
        tr = trace[i]
        for j in range(1, m + 1):
            s_diag = prev[j - 1] + (2 if ai == b[j - 1] else -1)
            s_up = prev[j] - 2
            s_left = curr[j - 1] - 2
            v, op = s_diag, 1
            if s_up > v:
                v, op = s_up, 2
            if s_left > v:
                v, op = s_left, 3
            if v <= 0:
                v, op = 0, 0
            curr[j] = v
            tr[j] = op
            if v > best_score:
                best_score = v
                best_pos = (i, j)
        prev = curr

    i, j = best_pos
    out_a, out_b = [], []
    while i > 0 and j > 0:
        op = trace[i][j]
        if op == 0:
            break
        if op == 1:
            out_a.append(a[i - 1])
            out_b.append(b[j - 1])
            i -= 1
            j -= 1
        elif op == 2:
            out_a.append(a[i - 1])
            out_b.append("-")
            i -= 1
        else:
            out_a.append("-")
            out_b.append(b[j - 1])
            j -= 1

    return best_score, "".join(reversed(out_a)), "".join(reversed(out_b))


def _compute_evo_distances(aln_a: str, aln_b: str) -> dict:
    """Compute p-distance, transitions/transversions, Jukes-Cantor (JC69), and Kimura 2-Parameter (K2P)."""
    ti_pairs = {("A", "G"), ("G", "A"), ("C", "T"), ("T", "C")}
    ungapped = 0
    matches = 0
    ti = 0
    tv = 0
    aln_len = len(aln_a)

    for ca, cb in zip(aln_a, aln_b):
        if ca in "ACGT" and cb in "ACGT":
            ungapped += 1
            if ca == cb:
                matches += 1
            elif (ca, cb) in ti_pairs:
                ti += 1
            else:
                tv += 1

    if ungapped == 0:
        return {
            "ungapped_len": 0,
            "aligned_len": aln_len,
            "matches": 0,
            "transitions": 0,
            "transversions": 0,
            "pct_identity": 0.0,
            "jc69_dist": None,
            "k2p_dist": None,
        }

    p = (ti + tv) / ungapped
    P = ti / ungapped
    Q = tv / ungapped
    pct_id = round(100.0 * matches / max(1, aln_len), 2)

    jc69 = None
    if p < 0.75:
        jc69 = round(-0.75 * math.log(1.0 - (4.0 * p) / 3.0), 4)

    k2p = None
    term1 = 1.0 - 2.0 * P - Q
    term2 = 1.0 - 2.0 * Q
    if term1 > 0.0 and term2 > 0.0:
        k2p = round(-0.5 * math.log(term1) - 0.25 * math.log(term2), 4)

    return {
        "ungapped_len": ungapped,
        "aligned_len": aln_len,
        "matches": matches,
        "transitions": ti,
        "transversions": tv,
        "pct_identity": pct_id,
        "jc69_dist": jc69,
        "k2p_dist": k2p,
    }


def _translate_best_frame(dna: str, codon_table: dict[str, str]) -> str:
    best = None
    for frame in range(3):
        aa = [codon_table.get(dna[i : i + 3], "X") for i in range(frame, len(dna) - 2, 3)]
        if not aa:
            continue
        stops = sum(1 for x in aa[:-1] if x == "*")
        cand = (stops, -len(aa), "".join(aa).rstrip("*"))
        if best is None or cand < best:
            best = cand
    return best[2] if best else ""


def _compare_proteins_blosum62(aa_a: str, aa_b: str) -> dict | None:
    """Smith-Waterman alignment using BLOSUM62 scoring with gap penalty -4."""
    if len(aa_a) < 30 or len(aa_b) < 30:
        return None
    n, m = len(aa_a), len(aa_b)
    prev = [0] * (m + 1)
    best_score = 0
    best_pos = (0, 0)
    trace = [bytearray(m + 1) for _ in range(n + 1)]

    for i in range(1, n + 1):
        ai = aa_a[i - 1]
        curr = [0] * (m + 1)
        tr = trace[i]
        for j in range(1, m + 1):
            bj = aa_b[j - 1]
            sub = _BLOSUM62.get((ai, bj), -1 if ai != bj else 4)
            s_diag = prev[j - 1] + sub
            s_up = prev[j] - 4
            s_left = curr[j - 1] - 4
            v, op = s_diag, 1
            if s_up > v:
                v, op = s_up, 2
            if s_left > v:
                v, op = s_left, 3
            if v <= 0:
                v, op = 0, 0
            curr[j] = v
            tr[j] = op
            if v > best_score:
                best_score = v
                best_pos = (i, j)
        prev = curr

    i, j = best_pos
    aligned = 0
    identical = 0
    similar = 0
    while i > 0 and j > 0:
        op = trace[i][j]
        if op == 0:
            break
        aligned += 1
        if op == 1:
            ca, cb = aa_a[i - 1], aa_b[j - 1]
            if ca == cb:
                identical += 1
                similar += 1
            elif _BLOSUM62.get((ca, cb), -1) > 0:
                similar += 1
            i -= 1
            j -= 1
        elif op == 2:
            i -= 1
        else:
            j -= 1

    if aligned == 0:
        return None
    return {
        "protein_identity_pct": round(100.0 * identical / aligned, 2),
        "protein_similarity_pct": round(100.0 * similar / aligned, 2),
        "protein_matches": identical,
        "protein_similar": similar,
        "protein_aligned_aa": aligned,
    }


def _align_single_marker(
    seq_a: str,
    seq_b: str,
    marker_cfg: dict,
    lineage_a: set[int],
    lineage_b: set[int],
) -> dict:
    a = seq_a[:1200]
    b = seq_b[:1200]
    fwd_score, fwd_a, fwd_b = _smith_waterman_dna(a, b)
    rev_b = _revcomp(b)
    rev_score, rev_aa, rev_bb = _smith_waterman_dna(a, rev_b)

    if rev_score > fwd_score:
        best_score, aln_a, aln_b = rev_score, rev_aa, rev_bb
        strand = "reverse-complement"
        b_oriented = rev_b
    else:
        best_score, aln_a, aln_b = fwd_score, fwd_a, fwd_b
        strand = "forward"
        b_oriented = b

    evo = _compute_evo_distances(aln_a, aln_b)
    min_len = max(1, min(len(a), len(b)))
    dna_score = round(min(100.0, max(0.0, 100.0 * best_score / (2.0 * min_len))), 1)
    coverage_pct = round(min(100.0, 100.0 * evo["aligned_len"] / min_len), 1)

    protein = None
    if marker_cfg.get("is_coding"):
        aa_a = _translate_best_frame(a, _get_codon_table(marker_cfg, lineage_a))
        aa_b = _translate_best_frame(b_oriented, _get_codon_table(marker_cfg, lineage_b))
        protein = _compare_proteins_blosum62(aa_a, aa_b)

    return {
        **evo,
        "dna_score": dna_score,
        "raw_score": best_score,
        "coverage_pct": coverage_pct,
        "strand": strand,
        "len_a": len(a),
        "len_b": len(b),
        "protein": protein,
    }


def prefetch_leaf_markers(leaves: list[dict], lineages: dict[int, set[int]]) -> dict[int, dict[str, dict]]:
    """Fetch applicable markers for all selected leaves with bounded NCBI concurrency."""
    tasks: list[tuple[int, dict]] = []
    for leaf in leaves:
        tid = leaf["taxid"]
        lset = lineages.get(tid, set())
        for m in MARKERS:
            if _marker_applicable(m, lset):
                tasks.append((tid, m))

    results: dict[int, dict[str, dict]] = {leaf["taxid"]: {} for leaf in leaves}
    with ThreadPoolExecutor(max_workers=3) as pool:
        futs = [(tid, m["id"], pool.submit(get_marker_sequence, tid, m)) for tid, m in tasks]
        for tid, mid, fut in futs:
            rec = fut.result()
            if rec is not None:
                results[tid][mid] = rec
    return results


def compare_leaf_pair(
    leaf_a: dict,
    leaf_b: dict,
    seqs_by_taxid: dict[int, dict[str, dict]],
    lineages: dict[int, set[int]],
    effective_mya: float | None = None,
) -> dict:
    tid_a, tid_b = leaf_a["taxid"], leaf_b["taxid"]
    la, lb = lineages.get(tid_a, set()), lineages.get(tid_b, set())
    sa_map, sb_map = seqs_by_taxid.get(tid_a, {}), seqs_by_taxid.get(tid_b, {})

    markers_used = []
    for m in MARKERS:
        mid = m["id"]
        if mid in sa_map and mid in sb_map:
            rec_a, rec_b = sa_map[mid], sb_map[mid]
            aln = _align_single_marker(rec_a["seq"], rec_b["seq"], m, la, lb)
            if aln["aligned_len"] < 100:
                continue
            markers_used.append(
                {
                    "marker_id": mid,
                    "marker": m["label"],
                    "accession_a": rec_a["accession"],
                    "accession_b": rec_b["accession"],
                    **aln,
                }
            )

    if not markers_used:
        return {
            "taxid_a": tid_a,
            "name_a": leaf_a["name"],
            "taxid_b": tid_b,
            "name_b": leaf_b["name"],
            "status": "unavailable",
            "reason": "No shared marker DNA (COX1, CYTB, 16S, RAG1, 18S, 28S, rbcL, ITS) found in NCBI nuccore.",
        }

    total_aln = sum(x["aligned_len"] for x in markers_used)
    total_matches = sum(x["matches"] for x in markers_used)
    total_ungapped = sum(x["ungapped_len"] for x in markers_used)
    pct_identity = round(100.0 * total_matches / max(1, total_aln), 2)
    dna_score = round(sum(x["dna_score"] * x["aligned_len"] for x in markers_used) / max(1, total_aln), 1)

    k2p_items = [x for x in markers_used if x["k2p_dist"] is not None]
    k2p_dist = (
        round(
            sum(x["k2p_dist"] * x["ungapped_len"] for x in k2p_items)
            / max(1, sum(x["ungapped_len"] for x in k2p_items)),
            4,
        )
        if k2p_items
        else None
    )

    jc_items = [x for x in markers_used if x["jc69_dist"] is not None]
    jc69_dist = (
        round(
            sum(x["jc69_dist"] * x["ungapped_len"] for x in jc_items)
            / max(1, sum(x["ungapped_len"] for x in jc_items)),
            4,
        )
        if jc_items
        else None
    )

    prot_items = [x["protein"] for x in markers_used if x.get("protein")]
    protein_identity_pct = None
    protein_similarity_pct = None
    protein_aligned_aa = 0
    if prot_items:
        protein_aligned_aa = sum(p["protein_aligned_aa"] for p in prot_items)
        protein_identity_pct = round(
            100.0 * sum(p["protein_matches"] for p in prot_items) / max(1, protein_aligned_aa),
            2,
        )
        protein_similarity_pct = round(
            100.0 * sum(p["protein_similar"] for p in prot_items) / max(1, protein_aligned_aa),
            2,
        )

    subst_rate_byr = None
    if k2p_dist is not None and effective_mya is not None and effective_mya > 0:
        total_byr = (2.0 * effective_mya) / 1000.0
        subst_rate_byr = round(k2p_dist / total_byr, 4)

    return {
        "taxid_a": tid_a,
        "name_a": leaf_a["name"],
        "taxid_b": tid_b,
        "name_b": leaf_b["name"],
        "status": "ok",
        "marker": " + ".join(x["marker_id"] for x in markers_used),
        "markers_count": len(markers_used),
        "markers_used": markers_used,
        "pct_identity": pct_identity,
        "dna_score": dna_score,
        "k2p_dist": k2p_dist,
        "jc69_dist": jc69_dist,
        "protein_identity_pct": protein_identity_pct,
        "protein_similarity_pct": protein_similarity_pct,
        "protein_aligned_aa": protein_aligned_aa,
        "matches": total_matches,
        "aligned_len": total_aln,
        "ungapped_len": total_ungapped,
        "substitutions_per_byr": subst_rate_byr,
    }


def _mafft_msa(seqs: list[tuple[int, str]]) -> dict[int, str] | None:
    mafft_bin = shutil.which("mafft")
    if not mafft_bin:
        return None
    with tempfile.NamedTemporaryFile("w", suffix=".fa", delete=False) as tf:
        for tid, s in seqs:
            tf.write(f">{tid}\n{s[:1200]}\n")
        tmp_path = Path(tf.name)
    try:
        proc = subprocess.run(
            [mafft_bin, "--auto", "--quiet", str(tmp_path)],
            capture_output=True,
            text=True,
            timeout=20,
            check=True,
        )
        out: dict[int, str] = {}
        curr_tid = None
        buf: list[str] = []
        for ln in proc.stdout.splitlines():
            if ln.startswith(">"):
                if curr_tid is not None:
                    out[curr_tid] = "".join(buf).upper()
                curr_tid = int(ln[1:].strip().split()[0])
                buf = []
            else:
                buf.append(ln.strip())
        if curr_tid is not None:
            out[curr_tid] = "".join(buf).upper()
        return out if len(out) == len(seqs) else None
    except Exception:
        return None
    finally:
        tmp_path.unlink(missing_ok=True)


def _center_star_msa(seqs: list[tuple[int, str]]) -> dict[int, str]:
    """Pure-Python progressive center-star MSA using pairwise Smith-Waterman alignments."""
    trimmed = [(tid, s[:1000]) for tid, s in seqs]
    center_tid, center_seq = max(trimmed, key=lambda x: len(x[1]))

    # Align every sequence against center_seq
    pairwise_to_center: dict[int, tuple[str, str]] = {}
    for tid, s in trimmed:
        if tid == center_tid:
            continue
        sf, af, bf = _smith_waterman_dna(center_seq, s)
        sr, ar, br = _smith_waterman_dna(center_seq, _revcomp(s))
        if sr > sf:
            pairwise_to_center[tid] = (ar, br)
        else:
            pairwise_to_center[tid] = (af, bf)

    # Map gaps relative to center_seq indices [0..len(center_seq)]
    # Simple common-core projection: find each center base position present in alignments
    L = len(center_seq)
    ins_counts = [0] * (L + 1)
    mapped_rows: dict[int, tuple[list[str], list[list[str]]]] = {}

    for tid, (ac, bs) in pairwise_to_center.items():
        # Locate alignment start in center_seq via substring anchor
        ungapped_c = ac.replace("-", "")
        start_idx = center_seq.find(ungapped_c[:30])
        if start_idx < 0:
            start_idx = 0
        base_chars = ["-"] * L
        inserts = [[] for _ in range(L + 1)]
        cpos = start_idx
        for ca, cb in zip(ac, bs):
            if ca == "-":
                idx = min(cpos, L)
                inserts[idx].append(cb)
            else:
                if cpos < L:
                    base_chars[cpos] = cb
                cpos += 1
        for k in range(L + 1):
            if len(inserts[k]) > ins_counts[k]:
                ins_counts[k] = len(inserts[k])
        mapped_rows[tid] = (base_chars, inserts)

    msa: dict[int, str] = {}
    center_out: list[str] = []
    for k in range(L):
        center_out.append("-" * ins_counts[k])
        center_out.append(center_seq[k])
    center_out.append("-" * ins_counts[L])
    msa[center_tid] = "".join(center_out)

    for tid, (base_chars, inserts) in mapped_rows.items():
        row_out: list[str] = []
        for k in range(L):
            ins = inserts[k]
            row_out.append("".join(ins) + "-" * (ins_counts[k] - len(ins)))
            row_out.append(base_chars[k])
        insL = inserts[L]
        row_out.append("".join(insL) + "-" * (ins_counts[L] - len(insL)))
        msa[tid] = "".join(row_out)

    return msa


def _neighbor_joining(labels: list[tuple[int, str]], dist: dict[tuple[int, int], float]) -> dict:
    """Saitou & Nei Neighbor-Joining returning a midpoint-ish rooted nested dict tree."""
    n = len(labels)
    if n == 1:
        tid, name = labels[0]
        return {"id": str(tid), "taxid": tid, "name": name, "branch_length": 0.0, "children": []}
    if n == 2:
        (ta, na), (tb, nb) = labels
        d = max(0.0001, dist[(ta, tb)])
        half = round(d / 2.0, 4)
        return {
            "id": "root",
            "taxid": None,
            "name": "Root",
            "branch_length": 0.0,
            "children": [
                {"id": str(ta), "taxid": ta, "name": na, "branch_length": half, "children": []},
                {"id": str(tb), "taxid": tb, "name": nb, "branch_length": half, "children": []},
            ],
        }

    active: list[int] = list(range(n))
    nodes: dict[int, dict] = {
        i: {"id": str(tid), "taxid": tid, "name": name, "branch_length": 0.0, "children": []}
        for i, (tid, name) in enumerate(labels)
    }
    D: dict[tuple[int, int], float] = {}
    for i, (ti, _) in enumerate(labels):
        for j, (tj, _) in enumerate(labels):
            D[(i, j)] = 0.0 if i == j else max(0.0, dist.get((ti, tj), dist.get((tj, ti), 0.3)))

    next_id = n
    while len(active) > 2:
        r = len(active)
        row_sum = {i: sum(D[(i, j)] for j in active if j != i) for i in active}
        best_q = float("inf")
        pair = (active[0], active[1])
        for idx_a in range(r):
            for idx_b in range(idx_a + 1, r):
                ia, ib = active[idx_a], active[idx_b]
                q = (r - 2) * D[(ia, ib)] - row_sum[ia] - row_sum[ib]
                if q < best_q:
                    best_q = q
                    pair = (ia, ib)

        ia, ib = pair
        dab = D[(ia, ib)]
        la = max(0.0, 0.5 * dab + (row_sum[ia] - row_sum[ib]) / (2.0 * (r - 2)))
        lb = max(0.0, dab - la)

        node_a = nodes[ia]
        node_b = nodes[ib]
        node_a["branch_length"] = round(la, 4)
        node_b["branch_length"] = round(lb, 4)

        u = next_id
        next_id += 1
        nodes[u] = {
            "id": f"clade-{u}",
            "taxid": None,
            "name": "",
            "branch_length": 0.0,
            "children": [node_a, node_b],
        }

        remaining = [k for k in active if k not in (ia, ib)]
        for k in remaining:
            duk = max(0.0, 0.5 * (D[(ia, k)] + D[(ib, k)] - dab))
            D[(u, k)] = duk
            D[(k, u)] = duk
        D[(u, u)] = 0.0
        active = [*remaining, u]

    ia, ib = active[0], active[1]
    rem_d = max(0.0, D[(ia, ib)])
    nodes[ia]["branch_length"] = round(rem_d / 2.0, 4)
    nodes[ib]["branch_length"] = round(rem_d / 2.0, 4)
    return {
        "id": "nj-root",
        "taxid": None,
        "name": "NJ Root",
        "branch_length": 0.0,
        "children": [nodes[ia], nodes[ib]],
    }


def build_nj_analysis(
    leaves: list[dict],
    seqs_by_taxid: dict[int, dict[str, dict]],
    comparisons: list[dict],
) -> dict | None:
    if len(leaves) < 2:
        return None

    # Find best marker present in ALL leaves for true MSA
    common_marker = None
    for m in MARKERS:
        mid = m["id"]
        if all(mid in seqs_by_taxid.get(l["taxid"], {}) for l in leaves):
            common_marker = m
            break

    dist_matrix: dict[tuple[int, int], float] = {}
    msa_method = None
    msa_marker = None
    msa_length = None

    if common_marker is not None:
        mid = common_marker["id"]
        raw_seqs = [(l["taxid"], seqs_by_taxid[l["taxid"]][mid]["seq"]) for l in leaves]
        msa = _mafft_msa(raw_seqs)
        if msa is not None:
            msa_method = "MAFFT Multiple Sequence Alignment + K2P NJ"
        else:
            msa = _center_star_msa(raw_seqs)
            msa_method = "Center-Star Progressive MSA + K2P NJ"
        msa_marker = common_marker["label"]
        msa_length = len(next(iter(msa.values())))

        for i in range(len(leaves)):
            for j in range(i + 1, len(leaves)):
                ta, tb = leaves[i]["taxid"], leaves[j]["taxid"]
                evo = _compute_evo_distances(msa[ta], msa[tb])
                d = evo["k2p_dist"]
                if d is None:
                    d = evo["jc69_dist"]
                if d is None:
                    d = round(1.0 - evo["pct_identity"] / 100.0, 4)
                dist_matrix[(ta, tb)] = d
                dist_matrix[(tb, ta)] = d
    else:
        # Fallback to pairwise multi-locus K2P / p-distance matrix
        pair_map = {(c["taxid_a"], c["taxid_b"]): c for c in comparisons}
        ok_count = 0
        for i in range(len(leaves)):
            for j in range(i + 1, len(leaves)):
                ta, tb = leaves[i]["taxid"], leaves[j]["taxid"]
                c = pair_map.get((ta, tb)) or pair_map.get((tb, ta))
                if c and c.get("status") == "ok":
                    ok_count += 1
                    d = c.get("k2p_dist")
                    if d is None:
                        d = c.get("jc69_dist")
                    if d is None:
                        d = round(1.0 - c["pct_identity"] / 100.0, 4)
                else:
                    d = 0.75
                dist_matrix[(ta, tb)] = d
                dist_matrix[(tb, ta)] = d
        if ok_count == 0:
            return None
        msa_method = "Pairwise Multi-Locus K2P Matrix + NJ"

    labels = [(l["taxid"], l["name"]) for l in leaves]
    tree = _neighbor_joining(labels, dist_matrix)
    return {
        "method": msa_method,
        "marker": msa_marker,
        "msa_length": msa_length,
        "tree": tree,
    }
