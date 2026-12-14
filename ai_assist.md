# AI Assist & Handoff Guide (`lifemap-topdown-explorer`)

> **MANDATORY RULE FOR HUMANS & AI AGENTS:**
> **Never push any commit to this repository without adding an entry to the `## 6. Change Log` section at the bottom of `ai_assist.md`.**
> This is enforced locally by `.githooks/pre-push` (`git config core.hooksPath .githooks`). (If you also want a GitHub Actions server-side check, refresh `gh` with `workflow` scope via `gh auth refresh -h github.com -s workflow`.)

---

## 1. Project Overview

An interactive **top-down Tree of Life explorer** built over Lifemap CNRS's full taxonomic hierarchy (`3,148,369` nodes), designed with zero Python web-framework dependencies (stdlib `http.server` + `sqlite3` + vanilla HTML/CSS/JS) so it runs comfortably even on a ~1 GB RAM VPS.

Repository: `https://github.com/amaljohn2304-cloud/lifemap-topdown-explorer` (`main`)

---

## 2. Data Sources & Local Build Pipeline

All tree data is pre-indexed into a local SQLite database (`taxonomy.db`) because parsing the 255 MB JSON directly in the browser is too slow and memory-heavy.

- **Source JSON:** `/home/icarus/lifemap_hierarchy.json` (`255.54 MB`, **not tracked in Git** — exceeds GitHub's 100 MB limit).
  Built during initial setup from:
  1. **Lifemap tree & coordinates:** `https://lifemap-back.univ-lyon1.fr/static/data/lmdata_R.parquet` (snapshot `2026-12-14`, `3,148,368` taxa + root `0` `Luca` = `3,148,369` total nodes; `2,786,449` leaves; max depth `40`).
  2. **Taxonomic ranks:** `nodes.dmp` from `https://ftp.ncbi.nlm.nih.gov/pub/taxonomy/taxdump.tar.gz` (`10` taxa absent from `nodes.dmp` defaulted to `"no rank"`).
  3. **English common names:** `https://raw.githubusercontent.com/Lifemap-ToL/taxonomy-all/main/en/TAXONOMIC-VERNACULAR-EN-LATEST.txt` (`183,523` taxid mappings).
  4. **TimeTree divergence ages (`age_mya`):** `https://raw.githubusercontent.com/Lifemap-ToL/lifemap-back/main/builder/taxo/timetreetimes.csv` (`15,646` matched taxa, rounded to `1` decimal place).
- **SQLite Index (`taxonomy.db`, ~485 MB, gitignored):**
  - Built from `lifemap_hierarchy.json` via `python3 build_db.py`.
  - Schema: `taxa(taxid INTEGER PRIMARY KEY, parent_taxid, name, rank, common_name, child_count, depth, age_mya REAL)` + indexes `idx_parent`, `idx_name_nocase` + FTS5 table `taxa_fts(name, common_name)`.
- **DNA Sequence Cache (`dna_cache.db`, gitignored):**
  - Created automatically at runtime by `dna_service.py` (`marker_cache` table).
  - Caches NCBI E-utilities hits indefinitely and misses for `86400` seconds (24h).
- **Node Descriptions Note:**
  - Neither `lifemap_hierarchy.json` nor `taxonomy.db` stores prose node descriptions (Lifemap's own frontend fetches descriptions on demand via Wikidata `query.wikidata.org` + Wikipedia REST `/api/rest_v1/page/summary/`). This is a clean future addition if wanted.

---

## 3. Codebase Architecture

| File | Purpose |
|---|---|
| `build_db.py` | Reads `/home/icarus/lifemap_hierarchy.json` and builds `taxonomy.db` (SQLite + FTS5). |
| `server.py` | `ThreadingHTTPServer` serving static files and JSON APIs (`/api/node`, `/api/node-context`, `/api/leaves`, `/api/search`, `/api/ancestry`, `/api/dna-compare`). |
| `dna_service.py` | On-demand NCBI E-utilities marker DNA fetcher (`COX1`, `CYTB`, `16S`, `RAG1`, `18S`, `28S`, `rbcL`, `ITS`), mitogenome feature-table gene slicer, Smith-Waterman DNA aligner, JC69 & K2P evolutionary distances, BLOSUM62 translated protein aligner, MAFFT / Center-Star MSA, and Saitou-Nei Neighbor-Joining tree builder. |
| `index.html` | 3-column UI: left sidebar (search, presets, selected list, ancestry intersection), center top-down SVG tree canvas + floating `#relatedness-float` panel, right sidebar (node context). |
| `style.css` | Dark scientific theme, 3-column grid, SVG node/edge highlighting (`MRCA`, gold `full`, cyan `partial`, indigo `lineage`, emerald `selected`), scrollable floating panel, and `#info-tooltip`. |
| `app.js` | Top-down tidy layout (`NODE_W=204`, `NODE_H=62`, `V_GAP=114`), pan/zoom, [`renderTreePreservingAnchor`](app.js) (prevents camera jump on expand/select), relative `api/...` paths (subpath-safe for `/lifemap/`), right-sidebar context fetching, floating Relatedness & DNA UI, NJ SVG phylogram renderer, and corner `ⓘ` tooltips. |

### Key Implementation Details
- **Subpath Compatibility:** `index.html` and `app.js` MUST keep relative URLs (`style.css`, `app.js`, `api/...`), never root-leading `/api/...`, because production serves the app under `/lifemap/`.
- **Viewport Anchoring:** Expanding/collapsing nodes (`toggleExpandNode`), `+ Load more`, and toggling selection directly on a canvas node MUST use `renderTreePreservingAnchor(taxid)` so the tree doesn't snap back to full view when subtree widths change.
- **Randomized End Leaves:** `sample_end_leaves` in `server.py` shuffles the starting branch frontier, performs round-robin random dives (`max_attempts = max(limit * 4, len(frontier) * 2)`), shuffles BFS fallback children, and shuffles final results so multi-branch clades don't repeat alphabetical `sp.` sequences.
- **Leaf-Only DNA Comparison:** `/api/dna-compare` strictly filters to `child_count == 0` (terminal leaves), skips non-leaves with a UI notice, and caps leaves at `8` per request to respect NCBI E-utilities rate limits (`_ncbi_sem = Semaphore(3)`).
- **Tooltips Inside Scrollable Containers:** `#info-tooltip` lives at `document.body` level with `position: fixed` so hovering `ⓘ` inside the scrollable `#relatedness-body` never clips.

---

## 4. Production Deployment (`140.245.205.68`)

- **Host:** `ubuntu@140.245.205.68` (hostname `candystore`, Ubuntu 24.04 `x86_64`, ~956 MiB RAM + 2.0 GiB swap, 45 GB disk).
- **App Directory:** `/opt/lifemap-viewer/` (`index.html`, `style.css`, `app.js`, `server.py`, `dna_service.py`, `taxonomy.db`, `dna_cache.db`).
- **System Services (all `active` & `enabled`):**
  1. `lifemap-viewer.service` (`/etc/systemd/system/lifemap-viewer.service`): runs `python3 /opt/lifemap-viewer/server.py --host 127.0.0.1 --port 8081` as `ubuntu`.
  2. `navidrome.service`: modified `/etc/navidrome/navidrome.toml` (backup at `/etc/navidrome/navidrome.toml.bak`) to bind `Address = "127.0.0.1"` and `Port = 4534`.
  3. `nginx.service` (`/etc/nginx/sites-available/navidrome-lifemap.conf`): listens on `*:4533`:
     - `/lifemap` → `301 /lifemap/` (`absolute_redirect off`)
     - `/lifemap/` → `proxy_pass http://127.0.0.1:8081/;`
     - `/` → `proxy_pass http://127.0.0.1:4534` (Navidrome web UI, WebSockets, Subsonic `/rest/`, audio streaming with `proxy_buffering off` and `client_max_body_size 0`).
- **Installed Remote Binary:** `/usr/bin/mafft` (`7.505-1`) for real Multiple Sequence Alignment (local Arch dev machine uses pure-Python Center-Star MSA fallback when `mafft` is absent).
- **Live URLs:**
  - Lifemap Explorer: `http://140.245.205.68:4533/lifemap/`
  - Navidrome (unchanged behavior): `http://140.245.205.68:4533/`
  - Local Dev Server: `http://127.0.0.1:8080/`

---

## 5. Things To Be Taken Care Of (Operational & Future Notes)

1. **Never break Navidrome or Nextcloud snap:**
   - Ports `80` and `443` on `140.245.205.68` are bound locally by `snap.nextcloud.apache.service` and blocked externally by Oracle Cloud's VCN Security List; **only port `4533` and `22` are open externally**.
   - Keep `/etc/nginx/sites-enabled/default` **deleted** so Nginx never attempts to bind port `80`.
2. **Never commit `*.db` or raw data dumps:**
   - `taxonomy.db` (~485 MB) and `lifemap_hierarchy.json` (~256 MB) exceed GitHub's 100 MB file limit. Keep `.gitignore` intact.
3. **Deploying Updates to `140.245.205.68`:**
   - Copy updated code files (`index.html`, `style.css`, `app.js`, `server.py`, `dna_service.py`) to `/opt/lifemap-viewer/` and run `sudo systemctl restart lifemap-viewer.service`.
   - Note: users may need `Ctrl+Shift+R` hard-refresh after frontend edits unless `?v=` cache-busting query strings are added to `index.html`.
   - If you update `dna_service.py` marker extraction logic, consider clearing `/opt/lifemap-viewer/dna_cache.db` (and local `dna_cache.db`) if cached misses/sequences need refreshing.
4. **Memory Budget (~956 MiB RAM on VPS):**
   - Keep `server.py` lightweight (stdlib + read-only SQLite). Avoid loading large Python ML/Bio packages or holding full JSON trees in RAM on the VPS.
5. **Git Push Enforcement Setup on New Clones:**
   - Run `git config core.hooksPath .githooks` once per clone so `.githooks/pre-push` blocks pushes lacking non-empty additions to `ai_assist.md`.
   - For server-side enforcement on GitHub PRs, refresh `gh` with `workflow` scope (`gh auth refresh -h github.com -s workflow`) and add a GitHub Actions workflow + branch protection on `main`.
6. **Potential Future Enhancements:**
   - Add `?v=` cache-busting on `style.css` / `app.js`.
   - Add an `NCBI_API_KEY` environment variable option in `dna_service.py` to raise NCBI E-utilities rate limit from 3 req/sec to 10 req/sec.
   - Add on-demand node descriptions via Wikidata (`P685`) + Wikipedia REST `page/summary/` cached in SQLite.
   - Add Open Tree of Life (`/v3/tree_of_life/induced_subtree`) integration for resolved phylogenetic topology on flat NCBI polytomies.

---

## 6. Change Log

- **2026-12-15 (Initial Session & Setup):**
  - Scraped/extracted full Lifemap Tree of Life (`lmdata_R.parquet`, `nodes.dmp`, `TAXONOMIC-VERNACULAR-EN-LATEST.txt`, `timetreetimes.csv`) into `/home/icarus/lifemap_hierarchy.json` (`3,148,369` nodes, `15,646` TimeTree `age_mya` ages).
  - Built `taxonomy.db` (`build_db.py`), stdlib HTTP + SQLite API (`server.py`), and top-down SVG tree explorer (`index.html`, `style.css`, `app.js`) with multi-point ancestry intersection highlighting (`MRCA`, full/partial overlaps, single lineages).
  - Fixed viewport jump on node expand/select via `renderTreePreservingAnchor` and recursive manual expansion in Focused mode.
  - Added right-side node context panel (`Immediate Children`, randomized `End-Leaf Examples` via `sample_end_leaves`, `Parent & Siblings`).
  - Added scrollable floating `Relatedness & Leaf DNA` panel beside the left sidebar with numerical step distances, `2 × MRCA_Mya` divergence time, Jaccard overlap, multi-marker NCBI leaf DNA comparison (`dna_service.py`), BLOSUM62 translated protein alignment, K2P/JC69 distances, substitution rates, MAFFT/Center-Star MSA + Neighbor-Joining SVG phylogram, and corner `ⓘ` hover tooltips.
  - Deployed to `ubuntu@140.245.205.68:/opt/lifemap-viewer/` via `lifemap-viewer.service` (`127.0.0.1:8081`) + Nginx reverse proxy on port `4533` (`/lifemap/` route alongside Navidrome moved to `127.0.0.1:4534`) + installed `mafft`.
  - Created GitHub repo `amaljohn2304-cloud/lifemap-topdown-explorer` and added `ai_assist.md` plus `.githooks/pre-push` (`core.hooksPath = .githooks`) to block any push that lacks additions to `ai_assist.md`.
