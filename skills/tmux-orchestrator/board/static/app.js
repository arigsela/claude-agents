"use strict";
(function () {
  const BASE_TITLE = "Conversation board";
  const pageTitle = (badge) => (badge > 0 ? `(${badge}) ${BASE_TITLE}` : BASE_TITLE);
  const BACKOFF = [1, 2, 4, 8];  // seconds; then every 8
  const STATE_LABEL = {
    "needs-you": "Needs you: a prompt waits in the terminal",
    "asks-you": "Asks you something (NEEDS_YES, NEEDS_CONTEXT or BLOCKED)",
    "your-turn": "Your turn: no status word",
    "done": "Done",
    "working": "Working",
    "waiting-agents": "Waiting on its agents",
    "waiting-orchestrator": "Waiting on its orchestrator",
    "ended": "Ended",
  };

  const $ = (id) => document.getElementById(id);
  // Every board value reaches the page through textContent, never as markup.
  function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }
  const basename = (p) => (p || "").replace(/\/+$/, "").split("/").pop();

  let board = { groups: [], ended: [], badge: 0 };
  let ws = null;
  let attempt = 0;
  let lastPane = null;
  let resizeTimer = null;
  let dragged = null;        // the group element being dragged; renders wait until it drops
  let pendingRender = false;
  const PR_URL = /^https:\/\/github\.com\/[\w.-]+\/[\w.-]+\/pull\/\d+$/;

  // --- terminal ---
  const term = new Terminal({ cursorBlink: true, fontSize: 13, scrollback: 5000,
    fontFamily: "Menlo, Monaco, 'Courier New', monospace", theme: { background: "#000000" } });
  const fit = new FitAddon.FitAddon();
  term.loadAddon(fit);
  term.open($("term"));

  const encoder = new TextEncoder();
  function sendBytes(bytes) {
    if (ws && ws.readyState === WebSocket.OPEN) ws.send(bytes);
  }
  term.onData((d) => sendBytes(encoder.encode(d)));
  term.onBinary((d) => sendBytes(Uint8Array.from(d, (c) => c.charCodeAt(0) & 255)));

  term.attachCustomKeyEventHandler((e) => {
    if (e.ctrlKey && e.altKey && e.code === "KeyJ") {
      if (e.type === "keydown") openNextWaiting();
      return false;
    }
    return true;
  });
  window.addEventListener("keydown", (e) => {
    if (e.ctrlKey && e.altKey && e.code === "KeyJ") {
      e.preventDefault();
      openNextWaiting();
    }
  });

  function sendJson(obj) {
    if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(obj));
  }

  function sendResize() {
    try { fit.fit(); } catch (e) { return; }
    if (Number.isInteger(term.cols) && Number.isInteger(term.rows) && term.cols > 0 && term.rows > 0) {
      sendJson({ type: "resize", cols: term.cols, rows: term.rows });
    }
  }
  function scheduleResize() {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(sendResize, 80);
  }
  new ResizeObserver(scheduleResize).observe($("term"));
  window.addEventListener("resize", scheduleResize);

  // --- status line ---
  function setStatus(text, isError) {
    const s = $("status");
    s.textContent = text || "";
    s.classList.toggle("err", !!isError);
  }

  // --- connection ---
  function connect() {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    ws = new WebSocket(`${proto}://${location.host}/ws`);
    ws.binaryType = "arraybuffer";
    ws.onopen = () => {
      attempt = 0;
      setStatus("");
      sendResize();
      if (lastPane) sendJson({ type: "open", pane: lastPane });
    };
    ws.onmessage = (ev) => {
      if (typeof ev.data !== "string") {
        term.write(new Uint8Array(ev.data));
        return;
      }
      let msg;
      try { msg = JSON.parse(ev.data); } catch (e) { return; }
      if (msg.type === "board") {
        board = msg.board;
        render();
      } else if (msg.type === "focus") {
        openPane(msg.pane);
      } else if (msg.type === "note") {
        setStatus(String(msg.message || ""), false);
      } else if (msg.type === "error") {
        setStatus(String(msg.message || "error"), true);
      }
    };
    ws.onclose = () => {
      const delay = BACKOFF[Math.min(attempt, BACKOFF.length - 1)];
      attempt += 1;
      setStatus(`Disconnected, retrying in ${delay}s`, true);
      setTimeout(connect, delay * 1000);
    };
    ws.onerror = () => { /* onclose follows */ };
  }

  // --- opening ---
  function allRows() {
    const rows = [];
    for (const g of board.groups || []) for (const r of g.rows) rows.push(r);
    return rows;
  }

  function openPane(pane) {
    if (!pane) return;
    lastPane = pane;
    term.reset();
    setStatus("");
    sendJson({ type: "open", pane: pane });
    render();
    term.focus();
  }

  // An outside row lives in its own app: the server brings that app forward.
  function openRow(r) {
    if (r.openable && r.pane) {
      openPane(r.pane);
    } else if (r.role === "outside") {
      setStatus("Opening its own terminal…", false);
      sendJson({ type: "jump", key: r.key });
    }
  }

  function openNextWaiting() {
    const r = allRows().find((x) => x.openable && x.pane && (x.state === "needs-you" || x.state === "asks-you" ||
      ((x.state === "your-turn" || x.state === "done") && x.unseen)));
    if (r) openRow(r);
  }
  $("next-waiting").addEventListener("click", openNextWaiting);

  function resume(sessionId) {
    sendJson({ type: "resume", session_id: sessionId });
  }

  function copy(text, button) {
    const done = () => { const old = button.textContent; button.textContent = "Copied"; setTimeout(() => { button.textContent = old; }, 1200); };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(done, () => setStatus("Copy failed", true));
    } else {
      setStatus("Copy needs a secure page", true);
    }
  }

  // --- rendering ---
  // Ready PRs (open, not a draft) when there are any, else the ones gh could not read, in grey.
  function prChip(all) {
    const prs = all.filter((p) => PR_URL.test(p.url));
    const ready = prs.filter((p) => p.state === "ready");
    const shown = ready.length ? ready : prs;
    if (!shown.length) return null;
    let cls = "pr-unknown";
    if (ready.length) {
      const checks = ready.map((p) => p.checks);
      cls = checks.includes("fail") ? "pr-fail" : checks.includes("pending") ? "pr-pending" : "pr-ready";
    }
    const chip = el("span", `chip pr ${cls}`, shown.length === 1 ? `PR #${shown[0].number}` : `${shown.length} PRs`);
    chip.title = shown.map((p) => `${p.repo}#${p.number}: ` +
      (p.state === "ready" ? `ready, checks ${p.checks || "none"}` : "state unknown to gh")).join("\n") +
      "\nClick to open" + (shown.length > 1 ? " the first" : "");
    chip.addEventListener("click", (e) => {
      e.stopPropagation();
      window.open(shown[0].url, "_blank", "noopener");
    });
    return chip;
  }

  const when = (epoch) => new Date(epoch * 1000).toLocaleString([],
    { weekday: "short", hour: "2-digit", minute: "2-digit", hour12: false });

  function renderTop() {
    const usage = board.usage || {};
    const u = $("usage");
    u.replaceChildren();
    for (const prof of Object.keys(usage).sort()) {
      const item = el("span", "u-item");
      item.appendChild(el("span", "u-prof", prof === "claude" ? "Claude" : prof));
      for (const [name, label, long] of [["five_hour", "5h", "5-hour"], ["seven_day", "week", "Weekly"]]) {
        const w = usage[prof][name];
        if (!w) continue;
        const s = el("span", w.used >= 95 ? "u-high" : w.used >= 80 ? "u-warn" : null, `${label} ${w.used}%`);
        s.title = `${long} limit resets ${when(w.resets_at)} (seen ${when(w.seen)})`;
        item.appendChild(s);
      }
      u.appendChild(item);
    }
    if (!u.childElementCount) {
      const s = el("span", null, "Plan usage: no data yet");
      s.title = "It comes from Claude Code's status line, through the claude-console handler";
      u.appendChild(s);
    }
    const c = board.counts || {};
    const counts = $("counts");
    counts.replaceChildren(
      el("span", c.needs ? "c-needs" : null, `${c.needs || 0} need you`),
      el("span", null, `${c.working || 0} working`),
      el("span", c.done ? "c-done" : null, `${c.done || 0} done`),
      el("span", c.prs ? "c-prs" : null, `${c.prs || 0} PRs ready`));
    $("auto-order").hidden = !(board.order || []).length;
  }

  // --- drag a group up or down; the server keeps the order ---
  function groupKeys() {
    return Array.from($("groups").children, (c) => c.dataset.key);
  }
  function addDrag(wrap) {
    wrap.draggable = true;
    wrap.addEventListener("dragstart", (e) => {
      dragged = wrap;
      wrap.classList.add("dragging");
      e.dataTransfer.effectAllowed = "move";
      e.dataTransfer.setData("text/plain", wrap.dataset.key);
    });
    wrap.addEventListener("dragover", (e) => {
      if (!dragged || dragged === wrap) return;
      e.preventDefault();
      const box = wrap.getBoundingClientRect();
      const after = e.clientY > box.top + box.height / 2;
      $("groups").insertBefore(dragged, after ? wrap.nextSibling : wrap);
    });
    wrap.addEventListener("drop", (e) => e.preventDefault());
    wrap.addEventListener("dragend", () => {
      const before = (board.groups || []).map((g) => g.key);
      const after = groupKeys();
      wrap.classList.remove("dragging");
      dragged = null;
      if (after.join("\n") !== before.join("\n")) sendJson({ type: "order", keys: after });
      if (pendingRender) render();
    });
  }
  $("auto-order").addEventListener("click", () => sendJson({ type: "order", keys: [] }));

  function rowEl(r) {
    const d = el("div", `row s-${r.state}${r.unseen ? " unseen" : ""}${r.role === "agent" ? " agent" : ""}${r.pane && r.pane === lastPane ? " selected" : ""}`);
    d.title = r.title || r.name || "";
    const dot = el("span", "dot");
    dot.title = STATE_LABEL[r.state] || "";
    d.appendChild(dot);
    const body = el("span", "body");
    body.appendChild(el("span", "name", r.name));
    if (r.cwd) body.appendChild(el("span", "cwd", basename(r.cwd)));
    if (r.since) body.appendChild(el("span", "since", r.since));
    if (r.word) body.appendChild(el("span", "chip word", r.word));
    if (r.profile && r.profile !== "claude") body.appendChild(el("span", "chip profile", r.profile));
    const chip = prChip(r.prs || []);
    if (chip) body.appendChild(chip);
    d.appendChild(body);
    if (r.resume_button && r.session_id) {
      const b = el("button", null, "Resume");
      b.addEventListener("click", (e) => { e.stopPropagation(); resume(r.session_id); });
      d.appendChild(b);
    }
    d.addEventListener("click", () => openRow(r));
    return d;
  }

  function endedEl(e) {
    const d = el("div", "ended-row");
    const line = el("div", "line");
    line.appendChild(el("span", "name", e.title));
    if (e.profile && e.profile !== "claude") line.appendChild(el("span", "chip profile", e.profile));
    const t = new Date(e.ended_at * 1000);
    line.appendChild(el("span", "since", t.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false })));
    d.appendChild(line);
    if (e.command) d.appendChild(el("code", null, e.command));
    const actions = el("div", "line");
    const c = el("button", null, "Copy");
    c.addEventListener("click", () => copy(e.command, c));
    actions.appendChild(c);
    if (e.role === "orchestrator") {
      const b = el("button", null, "Resume");
      b.addEventListener("click", () => resume(e.session_id));
      actions.appendChild(b);
    }
    d.appendChild(actions);
    return d;
  }

  function render() {
    if (dragged) {
      pendingRender = true;
      return;
    }
    pendingRender = false;
    renderTop();
    const groups = $("groups");
    groups.replaceChildren();
    for (const g of board.groups || []) {
      const wrap = el("div", "group");
      wrap.dataset.key = g.key;
      wrap.appendChild(el("div", "group-head", g.kind === "outside" ? "Outside tmux" : g.key));
      for (const r of g.rows) wrap.appendChild(rowEl(r));
      addDrag(wrap);
      groups.appendChild(wrap);
    }
    const ended = $("ended");
    ended.replaceChildren();
    for (const e of board.ended || []) ended.appendChild(endedEl(e));
    if (!(board.ended || []).length) ended.appendChild(el("div", "empty", "None"));

    const badge = board.badge || 0;
    document.title = pageTitle(badge);
    if (navigator.setAppBadge) navigator.setAppBadge(badge).catch(() => {});
  }

  // --- collapse ---
  $("collapse").addEventListener("click", () => {
    const c = document.body.classList.toggle("collapsed");
    $("collapse").textContent = c ? "⟩" : "⟨";
    scheduleResize();
  });

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }

  render();
  connect();
})();
