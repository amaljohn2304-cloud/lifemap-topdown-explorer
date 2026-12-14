(() => {
  const NODE_W = 204;
  const NODE_H = 62;
  const H_GAP = 22;
  const V_GAP = 114;
  const PAGE_SIZE = 60;

  function formatMya(age) {
    return age !== null && age !== undefined ? `${Number(age).toFixed(1)} Mya` : "";
  }

  const state = {
    selectedTaxids: [],
    ancestry: null,
    mode: "focused", // "focused" | "browse"
    nodeCache: new Map(), // taxid -> { ...node, childrenLoaded: [], hasMore: false }
    expandedNodes: new Set([0]), // nodes expanded in browse mode or extra-expanded in focused mode
    inspectedTaxid: 0,
    nodeContext: null,
    contextReqSeq: 0,
    relatednessOpen: true,
    dnaResults: null,
    dnaLoading: false,
    layoutNodes: [],
    layoutMap: new Map(),
    transform: { x: 0, y: 40, scale: 1 },
    dragging: false,
    dragMoved: false,
    dragStart: { x: 0, y: 0 },
  };

  // DOM refs
  const searchInput = document.getElementById("search-input");
  const clearSearchBtn = document.getElementById("clear-search-btn");
  const searchResultsEl = document.getElementById("search-results");
  const selectedCountEl = document.getElementById("selected-count");
  const selectedListEl = document.getElementById("selected-list");
  const clearSelectedBtn = document.getElementById("clear-selected-btn");
  const ancestrySummaryEl = document.getElementById("ancestry-summary");
  const inspectorBodyEl = document.getElementById("inspector-body");
  const rightChildrenCountEl = document.getElementById("right-children-count");
  const rightChildrenListEl = document.getElementById("right-children-list");
  const rightLeavesCountEl = document.getElementById("right-leaves-count");
  const rightLeavesListEl = document.getElementById("right-leaves-list");
  const shuffleLeavesBtn = document.getElementById("shuffle-leaves-btn");
  const rightSiblingsCountEl = document.getElementById("right-siblings-count");
  const rightParentBoxEl = document.getElementById("right-parent-box");
  const rightSiblingsListEl = document.getElementById("right-siblings-list");
  const toggleRelatednessBtn = document.getElementById("toggle-relatedness-btn");
  const relatednessFloatEl = document.getElementById("relatedness-float");
  const closeRelatednessBtn = document.getElementById("close-relatedness-btn");
  const relatednessBodyEl = document.getElementById("relatedness-body");
  const modeFocusedBtn = document.getElementById("mode-focused-btn");
  const modeBrowseBtn = document.getElementById("mode-browse-btn");
  const expandSelectedBtn = document.getElementById("expand-selected-btn");
  const fitBtn = document.getElementById("fit-btn");
  const zoomInBtn = document.getElementById("zoom-in-btn");
  const zoomOutBtn = document.getElementById("zoom-out-btn");
  const canvasContainer = document.getElementById("canvas-container");
  const svgEl = document.getElementById("tree-svg");
  const viewportGroup = document.getElementById("viewport-group");
  const edgesLayer = document.getElementById("edges-layer");
  const nodesLayer = document.getElementById("nodes-layer");
  const toastEl = document.getElementById("status-toast");

  let toastTimer = null;
  function showToast(msg) {
    toastEl.textContent = msg;
    toastEl.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      toastEl.hidden = true;
    }, 2400);
  }

  async function apiGet(url) {
    const res = await fetch(url);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return res.json();
  }

  async function ensureNodeLoaded(taxid, offset = 0) {
    const cached = state.nodeCache.get(taxid);
    if (cached && offset === 0 && (cached.childrenLoaded.length > 0 || cached.child_count === 0)) {
      return cached;
    }
    const data = await apiGet(`api/node?taxid=${taxid}&offset=${offset}&limit=${PAGE_SIZE}`);
    const existing = state.nodeCache.get(taxid);
    const mergedChildren =
      offset === 0 ? data.children : [...(existing?.childrenLoaded || []), ...data.children];

    // Deduplicate children by taxid
    const seen = new Set();
    const uniqueChildren = [];
    for (const c of mergedChildren) {
      if (!seen.has(c.taxid)) {
        seen.add(c.taxid);
        uniqueChildren.push(c);
        if (!state.nodeCache.has(c.taxid)) {
          state.nodeCache.set(c.taxid, {
            ...c,
            childrenLoaded: [],
            hasMore: c.child_count > 0,
          });
        }
      }
    }

    const entry = {
      ...data.node,
      childrenLoaded: uniqueChildren,
      hasMore: data.has_more,
    };
    state.nodeCache.set(taxid, entry);
    return entry;
  }

  async function refreshAncestry() {
    if (state.selectedTaxids.length === 0) {
      state.ancestry = null;
      return;
    }
    const q = state.selectedTaxids.join(",");
    state.ancestry = await apiGet(`api/ancestry?taxids=${encodeURIComponent(q)}`);
    // Populate nodeCache metadata for ancestry nodes
    const walk = (n) => {
      if (!n) return;
      if (!state.nodeCache.has(n.taxid)) {
        state.nodeCache.set(n.taxid, {
          taxid: n.taxid,
          parent_taxid: n.parent_taxid,
          name: n.name,
          rank: n.rank,
          common_name: n.common_name,
          child_count: n.child_count,
          depth: n.depth,
          age_mya: n.age_mya ?? null,
          childrenLoaded: [],
          hasMore: n.child_count > 0,
        });
      }
      for (const c of n.children || []) walk(c);
    };
    walk(state.ancestry.tree);
  }

  function buildAncestryLookup() {
    const hitCountMap = new Map();
    const hitTaxidsMap = new Map();
    if (state.ancestry && state.ancestry.tree) {
      const walk = (n) => {
        hitCountMap.set(n.taxid, n.hit_count);
        hitTaxidsMap.set(n.taxid, n.hit_taxids || []);
        for (const c of n.children || []) walk(c);
      };
      walk(state.ancestry.tree);
    }
    return { hitCountMap, hitTaxidsMap };
  }

  function getNodeCategory(taxid, hitCount) {
    const total = state.selectedTaxids.length;
    if (total === 0 || !hitCount) return "";
    if (hitCount === total) return "full";
    if (hitCount >= 2) return "partial";
    return "lineage";
  }

  function buildDisplayTree() {
    const { hitCountMap, hitTaxidsMap } = buildAncestryLookup();
    const selectedSet = new Set(state.selectedTaxids);
    const mrcaTaxid = state.ancestry?.mrca?.taxid ?? null;

    if (state.mode === "focused" && state.ancestry?.tree) {
      const buildExtraBranch = (c, guard = new Set()) => {
        if (guard.has(c.taxid)) return null;
        guard.add(c.taxid);
        const cached = state.nodeCache.get(c.taxid) || c;
        const cHit = hitCountMap.get(c.taxid) || 0;
        const isExp = state.expandedNodes.has(c.taxid);
        const subChildren = [];
        if (isExp && cached.childrenLoaded?.length > 0) {
          for (const gc of cached.childrenLoaded) {
            const sub = buildExtraBranch(gc, guard);
            if (sub) subChildren.push(sub);
          }
        }
        return {
          ...cached,
          hitCount: cHit,
          hitTaxids: hitTaxidsMap.get(c.taxid) || [],
          category: getNodeCategory(c.taxid, cHit),
          isSelected: selectedSet.has(c.taxid),
          isMrca: mrcaTaxid === c.taxid,
          isExpanded: isExp,
          children: subChildren,
          hasMore: isExp && Boolean(cached.hasMore),
          remaining: isExp ? Math.max(0, cached.child_count - (cached.childrenLoaded?.length || 0)) : 0,
        };
      };

      // Clone induced ancestry tree and optionally append manually expanded children
      const cloneNode = (src) => {
        const hitCount = src.hit_count || 0;
        const category = getNodeCategory(src.taxid, hitCount);
        const childMap = new Map();
        const children = [];

        for (const c of src.children || []) {
          const cloned = cloneNode(c);
          childMap.set(c.taxid, cloned);
          children.push(cloned);
        }

        let hasMore = false;
        let remaining = 0;
        if (state.expandedNodes.has(src.taxid)) {
          const cached = state.nodeCache.get(src.taxid);
          if (cached && cached.childrenLoaded.length > 0) {
            for (const c of cached.childrenLoaded) {
              if (!childMap.has(c.taxid)) {
                const branch = buildExtraBranch(c);
                if (branch) children.push(branch);
              }
            }
            hasMore = cached.hasMore;
            remaining = Math.max(0, cached.child_count - cached.childrenLoaded.length);
          }
        }

        return {
          taxid: src.taxid,
          parent_taxid: src.parent_taxid,
          name: src.name,
          rank: src.rank,
          common_name: src.common_name,
          child_count: src.child_count,
          depth: src.depth,
          age_mya: src.age_mya ?? null,
          hitCount,
          hitTaxids: src.hit_taxids || [],
          category,
          isSelected: selectedSet.has(src.taxid),
          isMrca: mrcaTaxid === src.taxid,
          isExpanded: state.expandedNodes.has(src.taxid) || children.length > 0,
          children,
          hasMore,
          remaining,
        };
      };
      return cloneNode(state.ancestry.tree);
    }

    // Browse mode (or focused mode with 0 selected)
    const buildBrowse = (taxid, guard = new Set()) => {
      if (guard.has(taxid)) return null;
      guard.add(taxid);
      const cached = state.nodeCache.get(taxid);
      if (!cached) return null;
      const hitCount = hitCountMap.get(taxid) || 0;
      const isExpanded = state.expandedNodes.has(taxid);
      const children = [];
      if (isExpanded && cached.childrenLoaded.length > 0) {
        for (const c of cached.childrenLoaded) {
          const childNode = buildBrowse(c.taxid, guard);
          if (childNode) children.push(childNode);
        }
      }
      // Sort so highlighted ancestry branches appear first, then alphabetical
      children.sort((a, b) => (b.hitCount - a.hitCount) || a.name.localeCompare(b.name) || (a.taxid - b.taxid));

      return {
        taxid: cached.taxid,
        parent_taxid: cached.parent_taxid,
        name: cached.name,
        rank: cached.rank,
        common_name: cached.common_name,
        child_count: cached.child_count,
        depth: cached.depth,
        age_mya: cached.age_mya ?? null,
        hitCount,
        hitTaxids: hitTaxidsMap.get(taxid) || [],
        category: getNodeCategory(taxid, hitCount),
        isSelected: selectedSet.has(taxid),
        isMrca: mrcaTaxid === taxid,
        isExpanded,
        children,
        hasMore: isExpanded && cached.hasMore,
        remaining: Math.max(0, cached.child_count - cached.childrenLoaded.length),
      };
    };

    return buildBrowse(0);
  }

  function layoutTopDown(root) {
    if (!root) return { nodes: [], edges: [] };

    // Attach virtual "Load more" child nodes if needed
    const prepare = (node) => {
      const displayChildren = [...node.children];
      if (node.hasMore && node.remaining > 0) {
        displayChildren.push({
          isMoreButton: true,
          parentTaxid: node.taxid,
          taxid: `more-${node.taxid}`,
          name: `+ Load ${Math.min(PAGE_SIZE, node.remaining)} more`,
          sublabel: `${node.remaining.toLocaleString()} remaining`,
          children: [],
          displayChildren: [],
          depth: node.depth + 1,
          category: "",
        });
      }
      node.displayChildren = displayChildren;
      for (const c of node.children) prepare(c);
    };
    prepare(root);

    // Bottom-up subtree widths
    const computeWidth = (node) => {
      const ch = node.displayChildren || [];
      if (ch.length === 0) {
        node.subtreeWidth = NODE_W;
        return node.subtreeWidth;
      }
      let sum = 0;
      for (let i = 0; i < ch.length; i++) {
        sum += computeWidth(ch[i]);
        if (i > 0) sum += H_GAP;
      }
      node.childrenBlockWidth = sum;
      node.subtreeWidth = Math.max(NODE_W, sum);
      return node.subtreeWidth;
    };
    computeWidth(root);

    // Top-down coordinate assignment
    const nodes = [];
    const edges = [];

    const assign = (node, leftX, level) => {
      node.y = level * V_GAP;
      const ch = node.displayChildren || [];
      if (ch.length === 0) {
        node.x = leftX + node.subtreeWidth / 2;
      } else {
        let cursor = leftX + Math.max(0, (node.subtreeWidth - node.childrenBlockWidth) / 2);
        for (const c of ch) {
          assign(c, cursor, level + 1);
          edges.push({ parent: node, child: c });
          cursor += c.subtreeWidth + H_GAP;
        }
        node.x = (ch[0].x + ch[ch.length - 1].x) / 2;
      }
      nodes.push(node);
    };
    assign(root, 0, 0);

    return { nodes, edges };
  }

  function truncate(str, maxLen) {
    if (!str) return "";
    return str.length > maxLen ? str.slice(0, maxLen - 1) + "\u2026" : str;
  }

  function svgElCreate(tag, attrs = {}) {
    const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [k, v] of Object.entries(attrs)) {
      el.setAttribute(k, String(v));
    }
    return el;
  }

  function applyTransform() {
    const { x, y, scale } = state.transform;
    viewportGroup.setAttribute("transform", `translate(${x}, ${y}) scale(${scale})`);
  }

  function fitToScreen() {
    if (state.layoutNodes.length === 0) return;
    let minX = Infinity;
    let maxX = -Infinity;
    let minY = Infinity;
    let maxY = -Infinity;
    for (const n of state.layoutNodes) {
      minX = Math.min(minX, n.x - NODE_W / 2);
      maxX = Math.max(maxX, n.x + NODE_W / 2);
      minY = Math.min(minY, n.y);
      maxY = Math.max(maxY, n.y + NODE_H + 22);
    }
    const rect = canvasContainer.getBoundingClientRect();
    const pad = 44;
    const treeW = Math.max(1, maxX - minX);
    const treeH = Math.max(1, maxY - minY);
    const scale = Math.min(1.15, Math.max(0.08, Math.min((rect.width - pad * 2) / treeW, (rect.height - pad * 2) / treeH)));
    const cx = (minX + maxX) / 2;
    const cy = (minY + maxY) / 2;
    state.transform = {
      scale,
      x: rect.width / 2 - cx * scale,
      y: Math.max(pad - minY * scale, rect.height / 2 - cy * scale),
    };
    applyTransform();
  }

  function focusOnNode(taxid) {
    const node = state.layoutMap.get(taxid);
    if (!node) return;
    const rect = canvasContainer.getBoundingClientRect();
    const scale = Math.max(state.transform.scale, 0.85);
    state.transform = {
      scale,
      x: rect.width / 2 - node.x * scale,
      y: rect.height / 2 - (node.y + NODE_H / 2) * scale,
    };
    applyTransform();
    state.inspectedTaxid = taxid;
    renderInspector();
    renderTreeOnlyHighlights();
  }

  function renderTreeOnlyHighlights() {
    for (const g of nodesLayer.querySelectorAll(".node-group")) {
      const tid = Number(g.dataset.taxid);
      g.classList.toggle("inspected", tid === state.inspectedTaxid);
    }
  }

  function renderTree(autoFit = false) {
    const root = buildDisplayTree();
    const { nodes, edges } = layoutTopDown(root);
    state.layoutNodes = nodes;
    state.layoutMap = new Map(nodes.filter((n) => !n.isMoreButton).map((n) => [n.taxid, n]));

    edgesLayer.innerHTML = "";
    nodesLayer.innerHTML = "";

    // Sort edges so highlighted edges render on top
    const edgeWeight = { "": 0, lineage: 1, partial: 2, full: 3 };
    edges.sort((a, b) => (edgeWeight[a.child.category] || 0) - (edgeWeight[b.child.category] || 0));

    for (const { parent, child } of edges) {
      const x1 = parent.x;
      const y1 = parent.y + NODE_H;
      const x2 = child.x;
      const y2 = child.y;
      const midY = (y1 + y2) / 2;
      const d = `M ${x1} ${y1} C ${x1} ${midY}, ${x2} ${midY}, ${x2} ${y2}`;
      const cls = child.category ? `edge ${child.category}` : "edge";
      edgesLayer.appendChild(svgElCreate("path", { d, class: cls }));
    }

    const totalSel = state.selectedTaxids.length;

    for (const n of nodes) {
      if (n.isMoreButton) {
        const g = svgElCreate("g", {
          class: "node-group",
          transform: `translate(${n.x - NODE_W / 2}, ${n.y})`,
        });
        g.appendChild(svgElCreate("rect", { width: NODE_W, height: NODE_H, class: "more-pill" }));
        const t1 = svgElCreate("text", { x: NODE_W / 2, y: 24, "text-anchor": "middle", class: "node-title" });
        t1.textContent = n.name;
        const t2 = svgElCreate("text", { x: NODE_W / 2, y: 40, "text-anchor": "middle", class: "node-meta" });
        t2.textContent = n.sublabel;
        g.append(t1, t2);
        g.addEventListener("click", async (e) => {
          e.stopPropagation();
          const cached = state.nodeCache.get(n.parentTaxid);
          await ensureNodeLoaded(n.parentTaxid, cached ? cached.childrenLoaded.length : 0);
          renderTreePreservingAnchor(n.parentTaxid);
        });
        nodesLayer.appendChild(g);
        continue;
      }

      const classes = ["node-group"];
      if (n.category) classes.push(n.category);
      if (n.isMrca) classes.push("mrca");
      if (n.isSelected) classes.push("selected");
      if (n.taxid === state.inspectedTaxid) classes.push("inspected");

      const g = svgElCreate("g", {
        class: classes.join(" "),
        transform: `translate(${n.x - NODE_W / 2}, ${n.y})`,
      });
      g.dataset.taxid = String(n.taxid);

      const ageLabel = formatMya(n.age_mya);
      const title = svgElCreate("title");
      title.textContent = `${n.name} (${n.rank}, taxid: ${n.taxid})${ageLabel ? `\nAge: ${ageLabel}` : ""}${n.common_name ? `\nCommon: ${n.common_name}` : ""}`;
      g.appendChild(title);

      g.appendChild(svgElCreate("rect", { width: NODE_W, height: NODE_H, class: "node-card" }));

      // Scientific name
      const nameTxt = svgElCreate("text", { x: 10, y: 20, class: "node-title" });
      nameTxt.textContent = truncate(n.name, 21);
      g.appendChild(nameTxt);

      // Rank + taxid
      const metaTxt = svgElCreate("text", { x: 10, y: 36, class: "node-meta" });
      metaTxt.textContent = truncate(`${n.rank} \u00b7 ${n.taxid}`, 26);
      g.appendChild(metaTxt);

      // Divergence age (Mya)
      if (ageLabel) {
        const ageTxt = svgElCreate("text", { x: 10, y: 50, class: "node-age" });
        ageTxt.textContent = ageLabel;
        g.appendChild(ageTxt);
      }

      // Quick select/deselect button at top-right
      const selBtnG = svgElCreate("g", {
        transform: `translate(${NODE_W - 26}, 7)`,
      });
      const selTitle = svgElCreate("title");
      selTitle.textContent = n.isSelected ? "Remove from selection" : "Add to selection (highlight ancestry)";
      selBtnG.appendChild(selTitle);
      selBtnG.appendChild(
        svgElCreate("rect", {
          width: 19,
          height: 17,
          class: `select-btn-rect ${n.isSelected ? "active" : ""}`,
        })
      );
      const selTxt = svgElCreate("text", {
        x: 9.5,
        y: 12.5,
        "text-anchor": "middle",
        class: "select-btn-text",
      });
      selTxt.textContent = n.isSelected ? "\u2713" : "+";
      selBtnG.appendChild(selTxt);
      selBtnG.addEventListener("click", (e) => {
        e.stopPropagation();
        toggleSelectedTaxid(n.taxid, n.taxid);
      });
      g.appendChild(selBtnG);

      // Intersection / MRCA badge at bottom-right
      if (n.isMrca && totalSel >= 2) {
        const bw = 42;
        const bx = NODE_W - bw - 8;
        const by = NODE_H - 22;
        g.appendChild(svgElCreate("rect", { x: bx, y: by, width: bw, height: 15, fill: "#fbbf24", class: "badge-rect" }));
        const bt = svgElCreate("text", { x: bx + bw / 2, y: by + 11, "text-anchor": "middle", class: "badge-text" });
        bt.textContent = "MRCA";
        g.appendChild(bt);
      } else if (totalSel >= 2 && n.hitCount >= 2) {
        const label = `${n.hitCount}/${totalSel}`;
        const bw = Math.max(28, label.length * 7 + 8);
        const bx = NODE_W - bw - 8;
        const by = NODE_H - 22;
        const fill = n.hitCount === totalSel ? "#f59e0b" : "#06b6d4";
        g.appendChild(svgElCreate("rect", { x: bx, y: by, width: bw, height: 15, fill, class: "badge-rect" }));
        const bt = svgElCreate("text", { x: bx + bw / 2, y: by + 11, "text-anchor": "middle", class: "badge-text" });
        bt.textContent = label;
        g.appendChild(bt);
      }

      // Expand / collapse toggle pill below node if it has children
      if (n.child_count > 0) {
        const isBrowse = state.mode === "browse" || totalSel === 0;
        const hasLoadedExtra = state.expandedNodes.has(n.taxid);
        const showMinus = isBrowse ? n.isExpanded : hasLoadedExtra;
        const pillLabel = showMinus ? "\u2212" : `+ ${n.child_count.toLocaleString()}`;
        const pw = Math.max(26, pillLabel.length * 6.2 + 12);
        const px = NODE_W / 2 - pw / 2;
        const py = NODE_H - 6;

        const toggleG = svgElCreate("g");
        const toggleTitle = svgElCreate("title");
        toggleTitle.textContent = showMinus ? "Collapse children" : `Expand children (${n.child_count.toLocaleString()})`;
        toggleG.appendChild(toggleTitle);
        toggleG.appendChild(svgElCreate("rect", { x: px, y: py, width: pw, height: 16, class: "toggle-pill" }));
        const tt = svgElCreate("text", { x: NODE_W / 2, y: py + 11.5, "text-anchor": "middle", class: "toggle-text" });
        tt.textContent = pillLabel;
        toggleG.appendChild(tt);
        toggleG.addEventListener("click", async (e) => {
          e.stopPropagation();
          await toggleExpandNode(n.taxid);
        });
        g.appendChild(toggleG);
      }

      g.addEventListener("click", (e) => {
        if (state.dragMoved) return;
        e.stopPropagation();
        state.inspectedTaxid = n.taxid;
        renderInspector();
        renderTreeOnlyHighlights();
      });

      nodesLayer.appendChild(g);
    }

    if (autoFit) {
      fitToScreen();
    } else {
      applyTransform();
    }
  }

  function renderTreePreservingAnchor(anchorTaxid) {
    const oldNode = anchorTaxid !== null && anchorTaxid !== undefined ? state.layoutMap.get(anchorTaxid) : null;
    const oldPos = oldNode ? { x: oldNode.x, y: oldNode.y } : null;
    renderTree(false);
    if (oldPos) {
      const newNode = state.layoutMap.get(anchorTaxid);
      if (newNode) {
        state.transform.x += (oldPos.x - newNode.x) * state.transform.scale;
        state.transform.y += (oldPos.y - newNode.y) * state.transform.scale;
        applyTransform();
        return;
      }
    }
    if (anchorTaxid === null || anchorTaxid === undefined) {
      fitToScreen();
    }
  }

  async function toggleExpandNode(taxid) {
    if (state.expandedNodes.has(taxid)) {
      state.expandedNodes.delete(taxid);
    } else {
      await ensureNodeLoaded(taxid, 0);
      state.expandedNodes.add(taxid);
    }
    renderTreePreservingAnchor(taxid);
  }

  async function toggleSelectedTaxid(taxid, anchorTaxid = null) {
    const idx = state.selectedTaxids.indexOf(taxid);
    if (idx >= 0) {
      state.selectedTaxids.splice(idx, 1);
    } else {
      state.selectedTaxids.push(taxid);
    }
    state.inspectedTaxid = taxid;
    await onSelectionChanged(anchorTaxid);
  }

  async function addSelectedTaxid(taxid) {
    if (!state.selectedTaxids.includes(taxid)) {
      state.selectedTaxids.push(taxid);
      state.inspectedTaxid = taxid;
      await onSelectionChanged(null);
    } else {
      focusOnNode(taxid);
    }
  }

  async function setPreset(taxids) {
    state.selectedTaxids = [...taxids];
    state.expandedNodes.clear();
    state.expandedNodes.add(0);
    state.inspectedTaxid = taxids[0] ?? 0;
    await onSelectionChanged(null);
  }

  let lastSearchResults = [];

  async function onSelectionChanged(anchorTaxid = null) {
    state.dnaResults = null;
    state.dnaLoading = false;
    await refreshAncestry();
    if (state.selectedTaxids.length === 0) {
      await ensureNodeLoaded(0, 0);
      state.expandedNodes.add(0);
    }
    renderSelectedList();
    renderAncestrySummary();
    renderRelatednessPanel();
    await ensureInspectorLoaded();
    renderInspector();
    updateToolbarButtons();
    if (!searchResultsEl.hidden && lastSearchResults.length > 0) {
      renderSearchResults(lastSearchResults);
    }
    if (anchorTaxid !== null && anchorTaxid !== undefined) {
      const oldNode = state.layoutMap.get(anchorTaxid);
      renderTreePreservingAnchor(anchorTaxid);
      if (!state.layoutMap.has(anchorTaxid) && oldNode) {
        fitToScreen();
      }
    } else {
      renderTree(true);
    }
  }

  async function ensureInspectorLoaded() {
    if (!state.nodeCache.has(state.inspectedTaxid)) {
      await ensureNodeLoaded(state.inspectedTaxid, 0);
    }
  }

  function renderSelectedList() {
    const count = state.selectedTaxids.length;
    selectedCountEl.textContent = String(count);
    clearSelectedBtn.hidden = count === 0;

    if (count === 0) {
      selectedListEl.innerHTML = `<p class="empty-hint">Search above or click <strong>+</strong> on any node in the tree to select points and highlight their shared ancestry.</p>`;
      return;
    }

    const items = state.ancestry?.selected || [];
    selectedListEl.innerHTML = "";
    for (const item of items) {
      const div = document.createElement("div");
      div.className = "selected-chip";
      div.innerHTML = `
        <div class="selected-chip-info">
          <div class="selected-chip-name">${escapeHtml(item.name)}</div>
          <div class="selected-chip-sub">${escapeHtml(item.rank)} &middot; taxid ${item.taxid}</div>
        </div>
        <button class="remove-btn" title="Remove">&times;</button>
      `;
      div.addEventListener("click", () => focusOnNode(item.taxid));
      div.querySelector(".remove-btn").addEventListener("click", (e) => {
        e.stopPropagation();
        toggleSelectedTaxid(item.taxid);
      });
      selectedListEl.appendChild(div);
    }
  }

  function renderAncestrySummary() {
    const count = state.selectedTaxids.length;
    if (count === 0 || !state.ancestry) {
      ancestrySummaryEl.innerHTML = `<p class="empty-hint">Select 1 or more taxa to trace and intersect their ancestry.</p>`;
      return;
    }

    const { mrca, full_intersection: fullList, partial_intersections: partialList } = state.ancestry;
    ancestrySummaryEl.innerHTML = "";

    if (mrca) {
      const mrcaAge = formatMya(mrca.age_mya);
      const mrcaCard = document.createElement("div");
      mrcaCard.className = "mrca-card";
      mrcaCard.innerHTML = `
        <div class="mrca-tag">${count === 1 ? "Selected Taxon" : `Most Recent Common Ancestor (${count}/${count})`}</div>
        <div class="mrca-name">${escapeHtml(mrca.name)}</div>
        <div class="mrca-meta">${escapeHtml(mrca.rank)} &middot; taxid ${mrca.taxid} &middot; depth ${mrca.depth}${mrcaAge ? ` &middot; ${mrcaAge}` : ""}</div>
      `;
      mrcaCard.addEventListener("click", () => focusOnNode(mrca.taxid));
      ancestrySummaryEl.appendChild(mrcaCard);
    }

    const fullBlock = document.createElement("div");
    fullBlock.innerHTML = `<div class="chain-block-title">${count === 1 ? "Lineage from Luca" : `Full Ancestry Intersection (${fullList.length} shared nodes)`}</div>`;
    const fullPills = document.createElement("div");
    fullPills.className = "chain-list";
    for (const node of fullList) {
      const age = formatMya(node.age_mya);
      const btn = document.createElement("button");
      btn.className = "chain-pill full";
      btn.textContent = age ? `${node.name} (${age})` : node.name;
      btn.title = `${node.name} (${node.rank}, taxid ${node.taxid})${age ? ` · ${age}` : ""}`;
      btn.addEventListener("click", () => focusOnNode(node.taxid));
      fullPills.appendChild(btn);
    }
    fullBlock.appendChild(fullPills);
    ancestrySummaryEl.appendChild(fullBlock);

    if (partialList.length > 0) {
      const partBlock = document.createElement("div");
      partBlock.innerHTML = `<div class="chain-block-title">Partial Overlaps (${partialList.length} subgroup nodes)</div>`;
      const partPills = document.createElement("div");
      partPills.className = "chain-list";
      for (const node of partialList.slice(0, 60)) {
        const age = formatMya(node.age_mya);
        const btn = document.createElement("button");
        btn.className = "chain-pill partial";
        btn.textContent = `${node.name} (${node.hit_count}/${count})`;
        btn.title = `Shared by ${node.hit_count} of ${count} selected taxa (${node.rank}, taxid ${node.taxid})${age ? ` · ${age}` : ""}`;
        btn.addEventListener("click", () => focusOnNode(node.taxid));
        partPills.appendChild(btn);
      }
      partBlock.appendChild(partPills);
      ancestrySummaryEl.appendChild(partBlock);
    }
  }

  function createContextItemRow(item, extraBadge = null) {
    const isSel = state.selectedTaxids.includes(item.taxid);
    const age = formatMya(item.age_mya);
    const row = document.createElement("div");
    row.className = "context-item";
    row.innerHTML = `
      <div class="context-item-main">
        <div class="context-item-name">${escapeHtml(item.name)}</div>
        <div class="context-item-meta">${escapeHtml(item.rank)} &middot; ${item.taxid}${age ? ` &middot; ${age}` : ""}${item.common_name ? ` &middot; ${escapeHtml(item.common_name)}` : ""}</div>
      </div>
      <div class="context-item-actions">
        ${extraBadge ? `<span class="mini-badge">${escapeHtml(extraBadge)}</span>` : ""}
        <button class="add-pill ${isSel ? "added" : ""}" title="${isSel ? "Remove from selection" : "Add to selection"}">${isSel ? "\u2713" : "+"}</button>
      </div>
    `;
    row.addEventListener("click", () => inspectFromRightPanel(item));
    row.querySelector(".add-pill").addEventListener("click", (e) => {
      e.stopPropagation();
      toggleSelectedTaxid(item.taxid, state.layoutMap.has(item.taxid) ? item.taxid : null);
    });
    return row;
  }

  function inspectFromRightPanel(item) {
    if (!state.nodeCache.has(item.taxid)) {
      state.nodeCache.set(item.taxid, {
        ...item,
        childrenLoaded: [],
        hasMore: item.child_count > 0,
      });
    }
    if (state.layoutMap.has(item.taxid)) {
      focusOnNode(item.taxid);
      return;
    }
    state.inspectedTaxid = item.taxid;
    renderInspector();
    renderTreeOnlyHighlights();
  }

  async function loadAndRenderNodeContext(taxid, forceReload = false) {
    if (!forceReload && state.nodeContext && state.nodeContext.node?.taxid === taxid) {
      renderRightContextSections(state.nodeContext);
      return;
    }
    const reqId = ++state.contextReqSeq;
    try {
      const ctx = await apiGet(`api/node-context?taxid=${taxid}&children_limit=80&siblings_limit=80&leaves_limit=16`);
      if (reqId !== state.contextReqSeq) return;
      state.nodeContext = ctx;
      if (ctx?.node && !state.nodeCache.has(ctx.node.taxid)) {
        state.nodeCache.set(ctx.node.taxid, {
          ...ctx.node,
          childrenLoaded: [],
          hasMore: ctx.node.child_count > 0,
        });
      }
      if (state.inspectedTaxid === taxid) {
        renderInspectorHeader(ctx.node);
        renderRightContextSections(ctx);
      }
    } catch (err) {
      console.error(err);
    }
  }

  function renderRightContextSections(ctx) {
    if (!ctx) return;

    // 1. Immediate Children
    rightChildrenCountEl.textContent = Number(ctx.children_total).toLocaleString();
    rightChildrenListEl.innerHTML = "";
    if (ctx.children.length === 0) {
      rightChildrenListEl.innerHTML = `<p class="empty-hint">No immediate children (this is a terminal leaf).</p>`;
    } else {
      for (const ch of ctx.children) {
        const badge = ch.child_count > 0 ? `${ch.child_count.toLocaleString()} ch` : "leaf";
        rightChildrenListEl.appendChild(createContextItemRow(ch, badge));
      }
      if (ctx.children_total > ctx.children.length) {
        const note = document.createElement("p");
        note.className = "empty-hint";
        note.textContent = `Showing first ${ctx.children.length} of ${ctx.children_total.toLocaleString()} immediate children.`;
        rightChildrenListEl.appendChild(note);
      }
    }

    // 2. End-Leaf Examples
    rightLeavesCountEl.textContent = String(ctx.leaves.length);
    shuffleLeavesBtn.hidden = ctx.children_total === 0;
    rightLeavesListEl.innerHTML = "";
    if (ctx.children_total === 0) {
      rightLeavesListEl.innerHTML = `<p class="empty-hint">This node itself is an end leaf.</p>`;
    } else if (ctx.leaves.length === 0) {
      rightLeavesListEl.innerHTML = `<p class="empty-hint">No end-leaf examples found.</p>`;
    } else {
      for (const leaf of ctx.leaves) {
        rightLeavesListEl.appendChild(createContextItemRow(leaf, "leaf"));
      }
    }

    // 3. Parent & Siblings
    rightParentBoxEl.innerHTML = "";
    if (ctx.parent) {
      const pAge = formatMya(ctx.parent.age_mya);
      const pCard = document.createElement("div");
      pCard.className = "parent-card";
      pCard.innerHTML = `
        <div class="context-item-main">
          <div class="parent-tag">Immediate Parent</div>
          <div class="context-item-name">${escapeHtml(ctx.parent.name)}</div>
          <div class="context-item-meta">${escapeHtml(ctx.parent.rank)} &middot; taxid ${ctx.parent.taxid}${pAge ? ` &middot; ${pAge}` : ""}</div>
        </div>
        <button class="add-pill ${state.selectedTaxids.includes(ctx.parent.taxid) ? "added" : ""}">${state.selectedTaxids.includes(ctx.parent.taxid) ? "\u2713" : "+"}</button>
      `;
      pCard.addEventListener("click", () => inspectFromRightPanel(ctx.parent));
      pCard.querySelector(".add-pill").addEventListener("click", (e) => {
        e.stopPropagation();
        toggleSelectedTaxid(ctx.parent.taxid, state.layoutMap.has(ctx.parent.taxid) ? ctx.parent.taxid : null);
      });
      rightParentBoxEl.appendChild(pCard);

      if (ctx.ancestors && ctx.ancestors.length > 1) {
        const crumbsWrap = document.createElement("div");
        crumbsWrap.className = "ancestor-crumbs";
        for (const anc of ctx.ancestors) {
          const b = document.createElement("button");
          b.className = "crumb-btn";
          b.textContent = anc.name;
          const aAge = formatMya(anc.age_mya);
          b.title = `${anc.name} (${anc.rank}, taxid ${anc.taxid})${aAge ? ` · ${aAge}` : ""}`;
          b.addEventListener("click", () => inspectFromRightPanel(anc));
          crumbsWrap.appendChild(b);
        }
        rightParentBoxEl.appendChild(crumbsWrap);
      }

      const sibLabel = document.createElement("div");
      sibLabel.className = "sub-label";
      sibLabel.textContent = "Siblings";
      rightParentBoxEl.appendChild(sibLabel);
    } else {
      rightParentBoxEl.innerHTML = `<p class="empty-hint">Root node (no parent or siblings).</p>`;
    }

    rightSiblingsCountEl.textContent = Number(ctx.siblings_total).toLocaleString();
    rightSiblingsListEl.innerHTML = "";
    if (ctx.parent) {
      if (ctx.siblings.length === 0) {
        rightSiblingsListEl.innerHTML = `<p class="empty-hint">No sibling nodes under ${escapeHtml(ctx.parent.name)}.</p>`;
      } else {
        for (const sib of ctx.siblings) {
          const badge = sib.child_count > 0 ? `${sib.child_count.toLocaleString()} ch` : "leaf";
          rightSiblingsListEl.appendChild(createContextItemRow(sib, badge));
        }
        if (ctx.siblings_total > ctx.siblings.length) {
          const note = document.createElement("p");
          note.className = "empty-hint";
          note.textContent = `Showing first ${ctx.siblings.length} of ${ctx.siblings_total.toLocaleString()} siblings.`;
          rightSiblingsListEl.appendChild(note);
        }
      }
    }
  }

  function renderInspectorHeader(n) {
    if (!n) {
      inspectorBodyEl.innerHTML = `<p class="empty-hint">Click any node in the top-down tree to inspect details.</p>`;
      return;
    }

    const isSelected = state.selectedTaxids.includes(n.taxid);
    const total = state.selectedTaxids.length;
    const hitCount = state.layoutMap.get(n.taxid)?.hitCount || 0;
    const ageLabel = formatMya(n.age_mya);

    inspectorBodyEl.innerHTML = `
      <div class="insp-title">${escapeHtml(n.name)}</div>
      ${n.common_name ? `<div class="insp-common">${escapeHtml(n.common_name)}</div>` : ""}
      <div class="insp-grid">
        <span class="insp-k">TaxID</span><span class="insp-v">${n.taxid}</span>
        <span class="insp-k">Rank</span><span class="insp-v">${escapeHtml(n.rank)}</span>
        <span class="insp-k">Depth</span><span class="insp-v">${n.depth}</span>
        <span class="insp-k">Direct children</span><span class="insp-v">${Number(n.child_count).toLocaleString()}</span>
        ${ageLabel ? `<span class="insp-k">Age (TimeTree)</span><span class="insp-v">${ageLabel}</span>` : ""}
        ${total > 0 ? `<span class="insp-k">Selected overlap</span><span class="insp-v">${hitCount} / ${total}</span>` : ""}
      </div>
      <div class="insp-actions">
        <button id="insp-select-btn" class="btn ${isSelected ? "btn-danger" : "btn-primary"}">
          ${isSelected ? "Remove from Selection" : "+ Add to Selection"}
        </button>
        ${
          n.child_count > 0
            ? `<button id="insp-expand-btn" class="btn">${state.expandedNodes.has(n.taxid) ? "Collapse Children" : "Expand Children"}</button>`
            : ""
        }
        ${
          n.taxid > 0
            ? `<a class="btn" href="https://lifemap.cnrs.fr/tree?tid=${n.taxid}" target="_blank" rel="noopener">Lifemap &nearr;</a>`
            : ""
        }
      </div>
    `;

    document
      .getElementById("insp-select-btn")
      .addEventListener("click", () => toggleSelectedTaxid(n.taxid, state.layoutMap.has(n.taxid) ? n.taxid : null));
    const expBtn = document.getElementById("insp-expand-btn");
    if (expBtn) {
      expBtn.addEventListener("click", async () => {
        if (!state.layoutMap.has(n.taxid)) {
          showToast("Switch to Browse mode or select a node to expand it on the canvas");
          return;
        }
        await toggleExpandNode(n.taxid);
      });
    }
  }

  function renderInspector() {
    const n = state.nodeCache.get(state.inspectedTaxid) || state.layoutMap.get(state.inspectedTaxid);
    renderInspectorHeader(n);
    loadAndRenderNodeContext(state.inspectedTaxid);
  }

  shuffleLeavesBtn.addEventListener("click", async () => {
    const tid = state.inspectedTaxid;
    try {
      const data = await apiGet(`api/leaves?taxid=${tid}&limit=16`);
      if (state.nodeContext && state.nodeContext.node?.taxid === tid) {
        state.nodeContext = { ...state.nodeContext, leaves: data.leaves || [] };
        renderRightContextSections(state.nodeContext);
      }
    } catch (err) {
      console.error(err);
    }
  });

  function updateToolbarButtons() {
    modeFocusedBtn.classList.toggle("active", state.mode === "focused");
    modeBrowseBtn.classList.toggle("active", state.mode === "browse");
    expandSelectedBtn.hidden = !(state.mode === "browse" && state.selectedTaxids.length > 0);
  }

  async function revealSelectedPathsInBrowse() {
    if (!state.ancestry?.selected) return;
    const toLoad = new Set([0]);
    for (const sel of state.ancestry.selected) {
      for (const tid of sel.lineage_taxids || []) {
        if (tid !== sel.taxid) toLoad.add(tid);
      }
    }
    await Promise.all([...toLoad].map((tid) => ensureNodeLoaded(tid, 0)));
    for (const tid of toLoad) state.expandedNodes.add(tid);
    renderTree(true);
    showToast(`Expanded ${toLoad.size} ancestral nodes`);
  }

  // Search handling
  let searchTimer = null;
  searchInput.addEventListener("input", () => {
    const q = searchInput.value.trim();
    clearSearchBtn.hidden = q.length === 0;
    clearTimeout(searchTimer);
    if (!q) {
      searchResultsEl.hidden = true;
      searchResultsEl.innerHTML = "";
      return;
    }
    searchTimer = setTimeout(async () => {
      try {
        const data = await apiGet(`api/search?q=${encodeURIComponent(q)}&limit=25`);
        renderSearchResults(data.results || []);
      } catch (err) {
        console.error(err);
      }
    }, 150);
  });

  clearSearchBtn.addEventListener("click", () => {
    searchInput.value = "";
    lastSearchResults = [];
    clearSearchBtn.hidden = true;
    searchResultsEl.hidden = true;
    searchResultsEl.innerHTML = "";
    searchInput.focus();
  });

  function renderSearchResults(results) {
    lastSearchResults = results;
    searchResultsEl.innerHTML = "";
    if (results.length === 0) {
      searchResultsEl.innerHTML = `<div class="search-item"><span class="empty-hint">No matching taxa found.</span></div>`;
      searchResultsEl.hidden = false;
      return;
    }
    for (const r of results) {
      const added = state.selectedTaxids.includes(r.taxid);
      const row = document.createElement("div");
      row.className = "search-item";
      row.innerHTML = `
        <div class="search-item-main">
          <div class="search-item-name">${escapeHtml(r.name)}</div>
          <div class="search-item-meta">${escapeHtml(r.rank)} &middot; taxid ${r.taxid}${r.common_name ? ` &middot; ${escapeHtml(r.common_name)}` : ""}</div>
        </div>
        <button class="add-pill ${added ? "added" : ""}">${added ? "Remove" : "+ Select"}</button>
      `;
      row.addEventListener("click", () => toggleSelectedTaxid(r.taxid));
      searchResultsEl.appendChild(row);
    }
    searchResultsEl.hidden = false;
  }

  // Presets & Toolbar
  for (const btn of document.querySelectorAll(".chip-btn[data-preset]")) {
    btn.addEventListener("click", () => {
      const ids = btn.dataset.preset.split(",").map((x) => Number(x.trim())).filter(Boolean);
      setPreset(ids);
    });
  }

  clearSelectedBtn.addEventListener("click", () => setPreset([]));

  modeFocusedBtn.addEventListener("click", async () => {
    state.mode = "focused";
    updateToolbarButtons();
    renderTree(true);
  });

  modeBrowseBtn.addEventListener("click", async () => {
    state.mode = "browse";
    await ensureNodeLoaded(0, 0);
    state.expandedNodes.add(0);
    updateToolbarButtons();
    renderTree(true);
  });

  expandSelectedBtn.addEventListener("click", revealSelectedPathsInBrowse);
  fitBtn.addEventListener("click", fitToScreen);

  function zoomBy(factor, clientX = null, clientY = null) {
    const rect = canvasContainer.getBoundingClientRect();
    const cx = clientX !== null ? clientX - rect.left : rect.width / 2;
    const cy = clientY !== null ? clientY - rect.top : rect.height / 2;
    const prevScale = state.transform.scale;
    const nextScale = Math.min(2.5, Math.max(0.05, prevScale * factor));
    const ratio = nextScale / prevScale;
    state.transform = {
      scale: nextScale,
      x: cx - (cx - state.transform.x) * ratio,
      y: cy - (cy - state.transform.y) * ratio,
    };
    applyTransform();
  }

  zoomInBtn.addEventListener("click", () => zoomBy(1.25));
  zoomOutBtn.addEventListener("click", () => zoomBy(0.8));

  // Pan & Wheel Zoom
  canvasContainer.addEventListener("mousedown", (e) => {
    if (e.button !== 0) return;
    state.dragging = true;
    state.dragMoved = false;
    state.dragStart = { x: e.clientX - state.transform.x, y: e.clientY - state.transform.y };
    canvasContainer.classList.add("dragging");
  });

  window.addEventListener("mousemove", (e) => {
    if (!state.dragging) return;
    const nx = e.clientX - state.dragStart.x;
    const ny = e.clientY - state.dragStart.y;
    if (Math.abs(nx - state.transform.x) > 3 || Math.abs(ny - state.transform.y) > 3) {
      state.dragMoved = true;
    }
    state.transform.x = nx;
    state.transform.y = ny;
    applyTransform();
  });

  window.addEventListener("mouseup", () => {
    state.dragging = false;
    canvasContainer.classList.remove("dragging");
    setTimeout(() => {
      state.dragMoved = false;
    }, 0);
  });

  canvasContainer.addEventListener(
    "wheel",
    (e) => {
      e.preventDefault();
      const factor = e.deltaY < 0 ? 1.12 : 0.89;
      zoomBy(factor, e.clientX, e.clientY);
    },
    { passive: false }
  );

  const infoTooltipEl = document.getElementById("info-tooltip");

  const INFO_TEXTS = {
    overall:
      "<strong>Overall Group Relatedness</strong><br/>Finds the deepest node shared by all selected taxa (MRCA).<br/>• <strong>Divergence Time:</strong> TimeTree Mya of the MRCA (or nearest dated ancestor if undated).<br/>• <strong>2× MRCA Time:</strong> Total combined independent evolutionary time along diverging branches.<br/>• <strong>Lineage Overlap:</strong> Jaccard similarity (shared ancestors ÷ union of ancestors).",
    pairwise:
      "<strong>Pairwise Relatedness &amp; Time Distance</strong><br/>For every pair (A, B), computes their individual MRCA, step count up to that MRCA (<code>steps A + steps B</code>), TimeTree divergence time, <code>2 × Mya</code> combined branch time, and Jaccard taxonomic lineage overlap.",
    dna:
      "<strong>Multi-Marker DNA &amp; Protein Comparison</strong><br/>Fetches all available homologous markers from NCBI nuccore (<code>COX1</code>, <code>CYTB</code>, <code>16S</code>, <code>RAG1</code>, <code>18S</code>, <code>28S</code>, <code>rbcL</code>, <code>ITS</code>; preferring full-length mitogenome gene slices) strictly for terminal leaf nodes (<code>child_count = 0</code>).<br/>• Aligns both strands with Smith-Waterman (<code>+2/-1/-2</code>) and aggregates a length-weighted multi-locus score.<br/>• <strong>Protein % / BLOSUM62:</strong> Translates coding markers in the best reading frame (auto-selecting Vertebrate/Invertebrate mtDNA or Standard codon table) and aligns amino acids with BLOSUM62.<br/>• <strong>K2P &amp; JC69:</strong> Saturation-corrected evolutionary distances separating transitions (A↔G, C↔T) from transversions.<br/>• <strong>Rate (/Byr):</strong> Estimated K2P substitutions per site per billion years (<code>K2P ÷ (2 × Mya / 1000)</code>).",
    nj:
      "<strong>MSA &amp; Neighbor-Joining Genetic Tree</strong><br/>When a single marker spans all selected leaves, aligns all sequences simultaneously via MAFFT (if installed) or Center-Star Progressive MSA, computes the pairwise K2P distance matrix, and reconstructs an evolutionary tree using the Saitou-Nei Neighbor-Joining algorithm. Falls back to the multi-locus K2P matrix if no single marker spans all leaves. Branch numbers show K2P substitutions/site.",
  };

  function makeInfoButton(key) {
    return `<button type="button" class="info-icon" data-info-key="${key}" aria-label="Details">i</button>`;
  }

  function showInfoTooltip(target) {
    const key = target.dataset.infoKey;
    const html = INFO_TEXTS[key];
    if (!html) return;
    infoTooltipEl.innerHTML = html;
    infoTooltipEl.hidden = false;
    const rect = target.getBoundingClientRect();
    const tipRect = infoTooltipEl.getBoundingClientRect();
    let left = rect.right + 8;
    if (left + tipRect.width > window.innerWidth - 10) {
      left = Math.max(10, rect.left - tipRect.width - 8);
    }
    let top = rect.top - 4;
    if (top + tipRect.height > window.innerHeight - 10) {
      top = Math.max(10, window.innerHeight - tipRect.height - 10);
    }
    infoTooltipEl.style.left = `${left}px`;
    infoTooltipEl.style.top = `${top}px`;
  }

  function hideInfoTooltip() {
    infoTooltipEl.hidden = true;
  }

  function formatEffectiveMya(mya, isExact, srcName) {
    if (mya === null || mya === undefined) return "Undated";
    const num = `${Number(mya).toFixed(1)} Mya`;
    return isExact ? num : `~${num} (via ${srcName})`;
  }

  function renderNjTreeSvg(nj) {
    const root = nj?.tree;
    if (!root) return "";

    // Assign vertical y positions to leaves and cumulative x distances from root
    let leafIdx = 0;
    const assignY = (node) => {
      if (!node.children || node.children.length === 0) {
        node._y = leafIdx++;
        return node._y;
      }
      const ys = node.children.map(assignY);
      node._y = (ys[0] + ys[ys.length - 1]) / 2;
      return node._y;
    };
    assignY(root);

    let maxDist = 0;
    const assignX = (node, acc) => {
      node._x = acc + (node.branch_length || 0);
      if (node._x > maxDist) maxDist = node._x;
      for (const c of node.children || []) assignX(c, node._x);
    };
    assignX(root, 0);

    const rowH = 26;
    const padL = 12;
    const padR = 148;
    const padT = 14;
    const padB = 14;
    const treeW = 190;
    const totalW = padL + treeW + padR;
    const totalH = Math.max(76, padT + padB + Math.max(1, leafIdx - 1) * rowH + 14);
    const scaleX = maxDist > 0 ? treeW / maxDist : 1;

    const svgParts = [];
    const drawNode = (node) => {
      const x = padL + node._x * scaleX;
      const y = padT + node._y * rowH;

      for (const c of node.children || []) {
        const cx = padL + c._x * scaleX;
        const cy = padT + c._y * rowH;
        // Orthogonal phylogram connector
        svgParts.push(`<path class="nj-branch" d="M ${x.toFixed(1)} ${y.toFixed(1)} V ${cy.toFixed(1)} H ${cx.toFixed(1)}" />`);
        if (c.branch_length > 0) {
          const midX = (x + cx) / 2;
          svgParts.push(
            `<text class="nj-len-label" x="${midX.toFixed(1)}" y="${(cy - 3).toFixed(1)}" text-anchor="middle">${Number(c.branch_length).toFixed(3)}</text>`
          );
        }
        drawNode(c);
      }

      if (!node.children || node.children.length === 0) {
        svgParts.push(`<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="3.2" fill="#10b981" />`);
        svgParts.push(
          `<text class="nj-leaf-label" x="${(x + 6).toFixed(1)}" y="${(y + 4).toFixed(1)}">${escapeHtml(truncate(node.name, 22))}</text>`
        );
      }
    };
    drawNode(root);

    return `<div class="nj-svg-wrap"><svg width="${totalW}" height="${totalH}" viewBox="0 0 ${totalW} ${totalH}">${svgParts.join("")}</svg></div>`;
  }

  async function runLeafDnaComparison() {
    const leafTaxids = (state.ancestry?.selected || [])
      .filter((n) => n.child_count === 0)
      .map((n) => n.taxid);
    if (leafTaxids.length < 2) {
      showToast("Select at least 2 leaf nodes (child_count = 0) to compare DNA");
      return;
    }
    state.dnaLoading = true;
    renderRelatednessPanel();
    try {
      state.dnaResults = await apiGet(`api/dna-compare?taxids=${encodeURIComponent(leafTaxids.join(","))}`);
    } catch (err) {
      console.error(err);
      showToast("DNA comparison request failed");
    } finally {
      state.dnaLoading = false;
      renderRelatednessPanel();
    }
  }

  function renderRelatednessPanel() {
    const count = state.selectedTaxids.length;
    const hasComparison = count >= 2 && state.ancestry?.relatedness;
    toggleRelatednessBtn.hidden = !hasComparison;

    if (!hasComparison) {
      relatednessFloatEl.hidden = true;
      relatednessBodyEl.innerHTML = "";
      hideInfoTooltip();
      return;
    }

    relatednessFloatEl.hidden = !state.relatednessOpen;
    if (!state.relatednessOpen) {
      hideInfoTooltip();
      return;
    }

    const { mrca, relatedness, selected } = state.ancestry;
    const { overall, pairs } = relatedness;
    const myaText = formatEffectiveMya(
      overall.effective_mya,
      overall.effective_mya_exact,
      overall.effective_mya_source
    );
    const totalMyrText =
      overall.total_evolutionary_myr !== null && overall.total_evolutionary_myr !== undefined
        ? `${overall.total_evolutionary_myr} Myr`
        : "Undated";

    const leaves = (selected || []).filter((n) => n.child_count === 0);
    const nonLeaves = (selected || []).filter((n) => n.child_count > 0);

    relatednessBodyEl.innerHTML = "";

    // 1. Overall Relatedness Summary
    const overallCard = document.createElement("div");
    overallCard.className = "rel-card";
    overallCard.innerHTML = `
      <div class="rel-card-head">
        <span class="rel-title">Overall Group Relatedness</span>
        ${makeInfoButton("overall")}
      </div>
      <div class="rel-stats-row">
        <div class="stat-box">
          <div class="stat-val">${escapeHtml(mrca ? mrca.name : "-")}</div>
          <div class="stat-lbl">MRCA (${escapeHtml(mrca ? mrca.rank : "")})</div>
        </div>
        <div class="stat-box">
          <div class="stat-val">${escapeHtml(myaText)}</div>
          <div class="stat-lbl">Split Age (2×: ${escapeHtml(totalMyrText)})</div>
        </div>
        <div class="stat-box">
          <div class="stat-val">${overall.jaccard_similarity_pct}%</div>
          <div class="stat-lbl">Lineage Overlap</div>
        </div>
      </div>
      <div class="sub-label">Ancestors back to ${escapeHtml(mrca ? mrca.name : "MRCA")}</div>
      <div class="steps-list">
        ${overall.steps_to_mrca
          .map(
            (s) => `
          <div class="step-row">
            <span class="step-name">${escapeHtml(s.name)} ${s.is_leaf ? '<span class="mini-badge">leaf</span>' : ""}</span>
            <span class="step-num">${s.steps} ancestor${s.steps === 1 ? "" : "s"} ago</span>
          </div>`
          )
          .join("")}
      </div>
    `;
    relatednessBodyEl.appendChild(overallCard);

    // 2. Pairwise Relatedness Metrics
    const pairsCard = document.createElement("div");
    pairsCard.className = "rel-card";
    pairsCard.innerHTML = `
      <div class="rel-card-head">
        <span class="rel-title">Pairwise Relatedness &amp; Time (${pairs.length})</span>
        ${makeInfoButton("pairwise")}
      </div>`;
    for (const p of pairs) {
      const pMya = formatEffectiveMya(p.effective_mya, p.effective_mya_exact, p.effective_mya_source);
      const pTotalMyr =
        p.total_evolutionary_myr !== null && p.total_evolutionary_myr !== undefined
          ? `${p.total_evolutionary_myr} Myr`
          : "Undated";
      const pc = document.createElement("div");
      pc.className = "pair-card";
      pc.innerHTML = `
        <div class="pair-head">${escapeHtml(p.name_a)} &harr; ${escapeHtml(p.name_b)}</div>
        <div class="pair-meta">
          MRCA: <strong>${escapeHtml(p.mrca_name)}</strong> (${escapeHtml(p.mrca_rank)}) &middot; <strong>${escapeHtml(pMya)}</strong><br/>
          Combined time (2&times;): <strong>${escapeHtml(pTotalMyr)}</strong> &middot;
          Ancestors ago: <strong>${p.steps_a}+${p.steps_b}=${p.total_steps}</strong> &middot;
          Overlap: <strong>${p.taxonomic_similarity_pct}%</strong>
        </div>
      `;
      pairsCard.appendChild(pc);
    }
    relatednessBodyEl.appendChild(pairsCard);

    // 3. Leaf-only Multi-Marker DNA + Protein + K2P/JC69 Comparison
    const dnaCard = document.createElement("div");
    dnaCard.className = "rel-card";
    dnaCard.innerHTML = `
      <div class="rel-card-head">
        <span class="rel-title">Multi-Marker Leaf DNA &amp; Protein</span>
        ${makeInfoButton("dna")}
      </div>
      <div class="section-header" style="margin-bottom:2px">
        <span class="empty-hint">Terminal leaves (<code>child_count = 0</code>)</span>
        <button id="run-dna-btn" class="btn btn-primary" ${leaves.length < 2 || state.dnaLoading ? "disabled" : ""}>
          ${state.dnaLoading ? "Fetching NCBI\u2026" : "Compare Leaf DNA"}
        </button>
      </div>
    `;

    if (nonLeaves.length > 0) {
      const note = document.createElement("p");
      note.className = "empty-hint";
      note.textContent = `Skipped non-leaf nodes: ${nonLeaves.map((n) => n.name).join(", ")}.`;
      dnaCard.appendChild(note);
    }

    if (state.dnaResults && state.dnaResults.comparisons) {
      for (const cmp of state.dnaResults.comparisons) {
        const item = document.createElement("div");
        if (cmp.status === "ok") {
          item.className = "dna-card";
          const protBadge =
            cmp.protein_identity_pct !== null && cmp.protein_identity_pct !== undefined
              ? `<span class="dna-pill protein">Protein: ${cmp.protein_identity_pct}% ID / ${cmp.protein_similarity_pct}% BLOSUM62</span>`
              : "";
          const k2pBadge =
            cmp.k2p_dist !== null && cmp.k2p_dist !== undefined
              ? `<span class="dna-pill evo">K2P: ${cmp.k2p_dist}${cmp.jc69_dist !== null ? ` · JC69: ${cmp.jc69_dist}` : ""}</span>`
              : "";
          const rateLine =
            cmp.substitutions_per_byr !== null && cmp.substitutions_per_byr !== undefined
              ? `<br/>Rate: <strong>${cmp.substitutions_per_byr}</strong> subs/site/Byr`
              : "";

          const markerRows = (cmp.markers_used || [])
            .map((m) => {
              const pStr = m.protein ? ` · Prot ${m.protein.protein_identity_pct}% (${m.protein.protein_similarity_pct}% sim)` : "";
              const kStr = m.k2p_dist !== null && m.k2p_dist !== undefined ? ` · K2P ${m.k2p_dist}` : "";
              return `<div class="marker-row"><strong>${escapeHtml(m.marker_id)}</strong>: ${m.pct_identity}% (${m.aligned_len} bp)${kStr}${pStr} &middot; <code>${escapeHtml(m.accession_a)}</code> vs <code>${escapeHtml(m.accession_b)}</code></div>`;
            })
            .join("");

          item.innerHTML = `
            <div class="pair-head">${escapeHtml(cmp.name_a)} &harr; ${escapeHtml(cmp.name_b)}</div>
            <div class="dna-metrics">
              <span class="dna-pill">${cmp.pct_identity}% DNA (${cmp.markers_count} loci)</span>
              <span class="dna-pill score">SW Score: ${cmp.dna_score}/100</span>
              ${protBadge}
              ${k2pBadge}
            </div>
            <div class="pair-meta">
              Markers: <strong>${escapeHtml(cmp.marker)}</strong> &middot; ${cmp.matches}/${cmp.aligned_len} bp${rateLine}
            </div>
            <div class="marker-breakdown">${markerRows}</div>
          `;
        } else {
          item.className = "dna-card unavailable";
          item.innerHTML = `
            <div class="pair-head">${escapeHtml(cmp.name_a)} &harr; ${escapeHtml(cmp.name_b)}</div>
            <div class="pair-meta">${escapeHtml(cmp.reason || "No shared marker DNA found.")}</div>
          `;
        }
        dnaCard.appendChild(item);
      }
    }

    relatednessBodyEl.appendChild(dnaCard);

    // 4. Neighbor-Joining Genetic Tree (MSA + NJ)
    if (state.dnaResults?.nj_analysis?.tree) {
      const nj = state.dnaResults.nj_analysis;
      const njCard = document.createElement("div");
      njCard.className = "rel-card";
      njCard.innerHTML = `
        <div class="rel-card-head">
          <span class="rel-title">Neighbor-Joining Genetic Tree</span>
          ${makeInfoButton("nj")}
        </div>
        <div class="pair-meta">
          Method: <strong>${escapeHtml(nj.method)}</strong>
          ${nj.marker ? `<br/>MSA Locus: <strong>${escapeHtml(nj.marker)}</strong> (${nj.msa_length} cols)` : ""}
        </div>
        ${renderNjTreeSvg(nj)}
      `;
      relatednessBodyEl.appendChild(njCard);
    }

    const runBtn = document.getElementById("run-dna-btn");
    if (runBtn) {
      runBtn.addEventListener("click", runLeafDnaComparison);
    }

    for (const icon of relatednessBodyEl.querySelectorAll(".info-icon")) {
      icon.addEventListener("mouseenter", () => showInfoTooltip(icon));
      icon.addEventListener("focus", () => showInfoTooltip(icon));
      icon.addEventListener("mouseleave", hideInfoTooltip);
      icon.addEventListener("blur", hideInfoTooltip);
    }
  }

  toggleRelatednessBtn.addEventListener("click", () => {
    state.relatednessOpen = !state.relatednessOpen;
    renderRelatednessPanel();
  });

  closeRelatednessBtn.addEventListener("click", () => {
    state.relatednessOpen = false;
    renderRelatednessPanel();
  });

  relatednessFloatEl.addEventListener("mousedown", (e) => e.stopPropagation());
  relatednessFloatEl.addEventListener("wheel", (e) => e.stopPropagation(), { passive: true });
  relatednessBodyEl.addEventListener("scroll", hideInfoTooltip, { passive: true });

  function escapeHtml(str) {
    return String(str ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  }

  // Initial boot: load root Luca (0) and its 3 domains, or support ?taxids=... URL param
  async function init() {
    await ensureNodeLoaded(0, 0);
    const params = new URLSearchParams(window.location.search);
    const initial = (params.get("taxids") || "")
      .split(",")
      .map((s) => Number(s.trim()))
      .filter((n) => Number.isInteger(n) && n >= 0);

    if (initial.length > 0) {
      state.selectedTaxids = initial;
      await refreshAncestry();
    }
    renderSelectedList();
    renderAncestrySummary();
    renderRelatednessPanel();
    renderInspector();
    updateToolbarButtons();
    renderTree(true);
  }

  init().catch((err) => {
    console.error(err);
    showToast("Failed to load taxonomy API");
  });
})();
