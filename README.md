# Top-Down Lifemap Hierarchy & Relatedness Explorer

An interactive, top-down Tree of Life web explorer built from Lifemap CNRS (`3,148,369` taxa), NCBI Taxonomy ranks, Lifemap English common names, TimeTree divergence ages (`15,646` dated clades), and on-demand NCBI marker DNA/protein phylogenetics.

## Features

- **Top-Down Collapsible Tree Layout:** Renders `Luca` (`taxid: 0`) at the top with smooth vertical branching, pan/zoom, and lazy child pagination.
- **Multi-Point Selection & Ancestry Intersection:** Select any number of taxa to highlight:
  - **MRCA** & full shared ancestry chain (gold)
  - **Partial overlaps** (`k/N`, cyan)
  - **Individual lineages** (indigo) and selected targets (emerald)
- **Node Context Panel (Right):** Shows the selected node's immediate children, randomized end-leaf examples (`↻ Shuffle`), and parent/ancestor breadcrumbs + siblings.
- **Relatedness & Leaf DNA Floating Panel:**
  - Numerical step counts (`ancestors ago`), TimeTree `Mya` and `2 × MRCA_Mya` divergence time, and Jaccard lineage overlap.
  - **Leaf-only Multi-Marker DNA & Protein Comparison:** Fetches homologous NCBI markers (`COX1`, `CYTB`, `16S`, `RAG1`, `18S`, `28S`, `rbcL`, `ITS`), performs Smith-Waterman alignment + BLOSUM62 translated protein alignment, computes **K2P / JC69** distances & substitution rates, and builds an **MSA + Neighbor-Joining** phylogram (`MAFFT` when installed, or pure-Python Center-Star MSA fallback).

## Setup & Run

1. Build `taxonomy.db` from `lifemap_hierarchy.json` (generated from Lifemap `lmdata_R.parquet`, NCBI `nodes.dmp`, `taxonomy-all`, and `timetreetimes.csv`):
   ```bash
   python3 build_db.py
   ```
2. Start the server (zero external Python dependencies):
   ```bash
   python3 server.py --host 127.0.0.1 --port 8080
   ```
   Optional: install `mafft` for faster multi-sequence alignment in Neighbor-Joining trees.

## Change Tracking (`ai_assist.md`)

All commits/pushes must add an entry to [`ai_assist.md`](ai_assist.md). Enable the local enforcement hook after cloning:
```bash
git config core.hooksPath .githooks
```

