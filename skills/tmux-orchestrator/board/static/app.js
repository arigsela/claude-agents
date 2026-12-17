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
    "waiting-agents": "Waiting on its agents: nothing for you yet",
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
  let renaming = null;       // the rename input being edited; renders wait until it closes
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
  // The wheel, sent to tmux as mouse reports by the board itself. xterm 6.0 scales a wheel step under 50px to
  // 0.3 of its distance, so a mouse-wheel notch (about 4px on macOS) and a slow trackpad swipe sent nothing.
  // A notch now scrolls at least one line; a trackpad scrolls by the distance moved.
  function wheelLines(e, cellH, rows, st) {
    const px = e.deltaMode === 1 ? e.deltaY * cellH : e.deltaMode === 2 ? e.deltaY * cellH * rows : e.deltaY;
    // Chrome reports wheelDeltaY as 3 x deltaY for a trackpad's pixel-precise steps, and as 120 a notch for a mouse
    const precise = e.deltaMode === 0 && Math.abs(Math.abs(e.wheelDeltaY || 0) - 3 * Math.abs(e.deltaY)) < 1;
    let lines;
    if (precise) {
      if (e.timeStamp - st.last > 300 || Math.sign(st.partial) !== Math.sign(px)) st.partial = 0;  // a new swipe
      st.partial += px / cellH;
      lines = Math.trunc(st.partial);
      st.partial -= lines;
    } else {
      lines = Math.sign(px) * Math.max(1, Math.round(Math.abs(px) / cellH));
    }
    st.last = e.timeStamp;
    return Math.max(-30, Math.min(30, lines));
  }
  function wheelToTmux(t, send) {
    const st = { partial: 0, last: 0 };
    t.attachCustomWheelEventHandler((e) => {
      const screen = t.element && t.element.querySelector(".xterm-screen");
      if (!screen || t.modes.mouseTrackingMode === "none" || e.shiftKey || e.deltaY === 0) return true;
      const box = screen.getBoundingClientRect();
      const cellW = box.width / t.cols, cellH = box.height / t.rows;
      if (!(cellW > 0 && cellH > 0)) return true;
      const lines = wheelLines(e, cellH, t.rows, st);
      if (lines) {  // SGR mouse report, the encoding tmux asks for: button 64 is wheel up, 65 wheel down
        const col = Math.max(1, Math.min(t.cols, Math.floor((e.clientX - box.left) / cellW) + 1));
        const row = Math.max(1, Math.min(t.rows, Math.floor((e.clientY - box.top) / cellH) + 1));
        send(encoder.encode(`\x1b[<${lines < 0 ? 64 : 65};${col};${row}M`.repeat(Math.abs(lines))));
      }
      e.preventDefault();
      return false;
    });
  }
  wheelToTmux(term, sendBytes);

  // Cmd+click on a file path opens that document, formatted, in its own window. The click is kept from the
  // terminal, and the server reads the path out of the pane: a long path is wrapped over several lines there.
  function docClicks(t, host, send) {
    host.addEventListener("mousedown", (e) => {
      if (!e.metaKey || e.button !== 0) return;
      const screen = host.querySelector(".xterm-screen");
      if (!screen) return;
      const box = screen.getBoundingClientRect();
      const col = Math.floor((e.clientX - box.left) / (box.width / t.cols));
      const row = Math.floor((e.clientY - box.top) / (box.height / t.rows));
      if (!(col >= 0 && col < t.cols && row >= 0 && row < t.rows)) return;
      e.preventDefault();
      e.stopPropagation();
      send({ type: "doc-at", col: col, row: row });
    }, true);
  }
  // true if the window opened. Only the server's own /doc address is ever opened.
  function openDoc(url) {
    if (typeof url !== "string" || !url.startsWith("/doc?path=")) return true;
    return !!window.open(url, "_blank", "popup,width=940,height=1000");
  }
  docClicks(term, $("term"), sendJson);

  // Select to copy. tmux, and Claude through it, copy a selection by sending the terminal OSC 52. xterm.js ignores
  // that unless told otherwise, so the highlight vanished and nothing was copied. Only setting the clipboard is
  // honoured: a request to read it ("?") is never answered.
  function clipboardFromTmux(t) {
    t.parser.registerOscHandler(52, (data) => {
      const b64 = data.slice(data.indexOf(";") + 1);
      if (!data.includes(";") || !b64 || b64 === "?" || b64.length > 2000000) return true;
      let text = "";
      try {
        text = new TextDecoder().decode(Uint8Array.from(atob(b64), (c) => c.charCodeAt(0)));
      } catch (e) { return true; }
      if (text && navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(
          () => setStatus(`Copied ${text.length} character${text.length === 1 ? "" : "s"}`, false),
          () => setStatus("Copy failed: click the board window, then select again", true));
      }
      return true;
    });
  }
  clipboardFromTmux(term);
  term.onData((d) => sendBytes(encoder.encode(d)));
  term.onBinary((d) => sendBytes(Uint8Array.from(d, (c) => c.charCodeAt(0) & 255)));

  // Board shortcuts, taken before either terminal sees the key: Ctrl+Alt+J next waiting, Ctrl+` the shell.
  const isNextKey = (e) => e.ctrlKey && e.altKey && e.code === "KeyJ";
  const isShellKey = (e) => e.ctrlKey && !e.altKey && !e.metaKey && e.code === "Backquote";
  function boardKey(e) {
    if (!isNextKey(e) && !isShellKey(e)) return true;
    if (e.type === "keydown") {
      if (isNextKey(e)) openNextWaiting(); else toggleShell();
    }
    return false;
  }
  term.attachCustomKeyEventHandler(boardKey);
  window.addEventListener("keydown", (e) => {
    if ((isNextKey(e) || isShellKey(e)) && !e.target.closest(".xterm")) {  // inside a terminal, boardKey ran
      e.preventDefault();
      boardKey(e);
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
  let noteTimer = null;
  function note(text, isError) {  // a status line that clears itself, unless something else replaced it first
    setStatus(text, isError);
    clearTimeout(noteTimer);
    noteTimer = setTimeout(() => { if ($("status").textContent === text) setStatus(""); }, 8000);
  }

  // --- connection ---
  function connect() {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    ws = new WebSocket(`${proto}://${location.host}/ws`);
    ws.binaryType = "arraybuffer";
    ws.onopen = () => {
      attempt = 0;
      setStatus("");
      term.reset();  // a new socket is a new tmux client, which sends every mode again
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
      } else if (msg.type === "new-form") {
        fillNewForm(msg);
      } else if (msg.type === "new-done") {
        $("new-dialog").close();
      } else if (msg.type === "new-error") {
        newFailed(String(msg.message || "Could not start it"));
      } else if (msg.type === "doc") {
        if (!openDoc(msg.url)) setStatus("Chrome blocked the document window: allow pop-ups for the board", true);
      } else if (msg.type === "doc-none") {
        setStatus("No document under that click", false);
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
    // No term.reset() here. The server moves the same tmux client to the new pane, and tmux sends the mouse,
    // paste and screen modes once, when a client attaches. A reset dropped them: after a switch the wheel and a
    // drag no longer reached the conversation, and the page selected text across both panes itself.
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

  // --- New: start an orchestrator. The server checks every field again and starts the tmux session. ---
  function fillNewForm(msg) {
    const list = $("new-folders");
    list.replaceChildren();
    for (const f of Array.isArray(msg.folders) ? msg.folders : []) {
      const o = document.createElement("option");
      o.value = String(f);
      list.appendChild(o);
    }
    const sel = $("new-profile"), keep = sel.value || localStorage.getItem("board.newProfile") || "";
    const names = (Array.isArray(msg.profiles) ? msg.profiles : []).map(String);
    sel.replaceChildren();
    for (const p of names) {
      const o = el("option", null, p === "claude" ? "Claude" : p);
      o.value = p;
      sel.appendChild(o);
    }
    if (names.includes(keep)) sel.value = keep;
    $("new-profile-row").hidden = names.length < 2;
  }
  function newFailed(text) {
    $("new-error").textContent = text;
    $("new-start").disabled = false;
  }
  $("new-orch").addEventListener("click", () => {
    $("new-error").textContent = "";
    $("new-start").disabled = false;
    $("new-name").value = "";
    $("new-prompt").value = "";
    sendJson({ type: "new-form" });
    $("new-dialog").showModal();
    $("new-name").focus();
  });
  $("new-cancel").addEventListener("click", () => $("new-dialog").close());
  $("new-dialog").addEventListener("close", () => term.focus());
  $("new-prompt").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) $("new-form").requestSubmit();
  });
  $("new-form").addEventListener("submit", (e) => {
    e.preventDefault();
    if (!ws || ws.readyState !== WebSocket.OPEN) return newFailed("Not connected to the board");
    $("new-error").textContent = "";
    $("new-start").disabled = true;
    localStorage.setItem("board.newProfile", $("new-profile").value);
    sendJson({ type: "new", name: $("new-name").value, folder: $("new-folder").value,
      profile: $("new-profile").value || "claude", prompt: $("new-prompt").value });
  });

  // --- shell panel: a second terminal on its own socket, for aws, tofu and the like. Its tmux session
  // (board-shell) keeps running when the panel is hidden or the page closes. ---
  const SHELLS = ["zsh", "bash", "sh", "fish", "-zsh", "-bash"];
  const shellTerm = new Terminal({ cursorBlink: true, fontSize: 13, scrollback: 5000,
    fontFamily: "Menlo, Monaco, 'Courier New', monospace", theme: { background: "#000000" } });
  const shellFit = new FitAddon.FitAddon();
  shellTerm.loadAddon(shellFit);
  shellTerm.attachCustomKeyEventHandler(boardKey);
  let shellWs = null, shellOpen = false, shellMounted = false, shellEnded = false, shellTimer = null;

  function shellNote(text, isError) {
    $("shell-note").textContent = text || "";
    $("shell-note").classList.toggle("err", !!isError);
  }
  function shellSend(obj) {
    if (shellWs && shellWs.readyState === WebSocket.OPEN) shellWs.send(JSON.stringify(obj));
  }
  function shellSize() {
    try { shellFit.fit(); } catch (e) { return null; }
    const ok = Number.isInteger(shellTerm.cols) && Number.isInteger(shellTerm.rows) &&
      shellTerm.cols > 0 && shellTerm.rows > 0;
    return ok ? { cols: shellTerm.cols, rows: shellTerm.rows } : null;
  }
  function shellStart() {
    shellEnded = false;
    shellTerm.reset();
    shellNote("");
    shellSend({ type: "start", pane: lastPane, ...(shellSize() || {}) });
  }
  function shellConnect() {
    if (shellWs || !shellOpen) return;
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const sock = new WebSocket(`${proto}://${location.host}/ws/shell`);
    shellWs = sock;
    sock.binaryType = "arraybuffer";
    sock.onopen = shellStart;
    sock.onmessage = (ev) => {
      if (typeof ev.data !== "string") {
        shellTerm.write(new Uint8Array(ev.data));
        return;
      }
      let msg;
      try { msg = JSON.parse(ev.data); } catch (e) { return; }
      if (msg.type === "tabs") {
        renderShellTabs(Array.isArray(msg.tabs) ? msg.tabs : []);
      } else if (msg.type === "doc") {
        if (!openDoc(msg.url)) shellNote("Chrome blocked the document window: allow pop-ups for the board", true);
      } else if (msg.type === "doc-none") {
        shellNote("No document under that click", false);
      } else if (msg.type === "shell-ended") {
        shellEnded = true;
        renderShellTabs([]);
        shellNote("The last shell exited. Press Enter for a new one.", false);
      } else if (msg.type === "shell-error") {
        shellNote(String(msg.message || "shell error"), true);
      }
    };
    sock.onclose = () => {
      if (shellWs !== sock) return;
      shellWs = null;
      if (shellOpen) {
        shellNote("Disconnected, retrying…", true);
        setTimeout(shellConnect, 2000);
      }
    };
    sock.onerror = () => { /* onclose follows */ };
  }
  function renderShellTabs(tabs) {
    const box = $("shell-tabs");
    box.replaceChildren();
    for (const t of tabs) {
      const running = SHELLS.includes(t.command) ? "" : ` · ${t.command}`;
      const b = el("button", `shell-tab${t.active ? " active" : ""}`, `${basename(t.folder) || "/"}${running}`);
      b.type = "button";
      b.title = String(t.folder || "");
      b.addEventListener("click", () => {
        shellSend({ type: "tab-select", id: t.id });
        shellTerm.focus();
      });
      box.appendChild(b);
    }
  }
  const shellBytes = (bytes) => {
    if (shellWs && shellWs.readyState === WebSocket.OPEN) shellWs.send(bytes);
  };
  shellTerm.onData((d) => {
    if (shellEnded) {
      if (d === "\r") shellStart();
      return;
    }
    shellBytes(encoder.encode(d));
  });
  shellTerm.onBinary((d) => shellBytes(Uint8Array.from(d, (c) => c.charCodeAt(0) & 255)));
  wheelToTmux(shellTerm, shellBytes);
  clipboardFromTmux(shellTerm);
  docClicks(shellTerm, $("shell-term"), shellSend);

  function toggleShell(want) {
    shellOpen = typeof want === "boolean" ? want : !shellOpen;
    localStorage.setItem("board.shellOpen", shellOpen ? "1" : "");
    $("shell-panel").hidden = !shellOpen;
    $("shell-toggle").classList.toggle("on", shellOpen);
    if (!shellOpen) {  // detach: the tmux session and whatever runs in it stay
      const sock = shellWs;
      shellWs = null;
      if (sock) sock.close();
      term.focus();
      return;
    }
    if (!shellMounted) {
      shellMounted = true;
      shellTerm.open($("shell-term"));
      new ResizeObserver(() => {
        clearTimeout(shellTimer);
        shellTimer = setTimeout(() => {
          const size = shellOpen && shellSize();
          if (size) shellSend({ type: "resize", ...size });
        }, 80);
      }).observe($("shell-term"));
    }
    shellConnect();
    shellTerm.focus();
  }
  $("shell-toggle").addEventListener("click", () => toggleShell());
  $("shell-hide").addEventListener("click", () => toggleShell(false));
  $("shell-add").addEventListener("click", () => {
    shellNote("");
    shellSend({ type: "tab-new", pane: lastPane });
    shellTerm.focus();
  });

  // drag the grip to resize; the height is remembered
  const savedH = parseInt(localStorage.getItem("board.shellH") || "", 10);
  if (savedH > 0) $("shell-panel").style.setProperty("--shell-h", `${savedH}px`);
  $("shell-grip").addEventListener("pointerdown", (e) => {
    e.preventDefault();
    const grip = $("shell-grip"), main = $("main");
    grip.setPointerCapture(e.pointerId);
    grip.classList.add("dragging");
    const move = (ev) => {
      const box = main.getBoundingClientRect();
      const h = Math.round(Math.min(box.height - 80, Math.max(90, box.bottom - ev.clientY)));
      $("shell-panel").style.setProperty("--shell-h", `${h}px`);
      localStorage.setItem("board.shellH", String(h));
    };
    const up = () => {
      grip.classList.remove("dragging");
      grip.removeEventListener("pointermove", move);
      grip.removeEventListener("pointerup", up);
      grip.removeEventListener("pointercancel", up);
    };
    grip.addEventListener("pointermove", move);
    grip.addEventListener("pointerup", up);
    grip.addEventListener("pointercancel", up);
  });
  $("shell-grip").addEventListener("dblclick", () => {  // back to the size the panel starts with
    $("shell-panel").style.removeProperty("--shell-h");
    localStorage.removeItem("board.shellH");
  });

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
  // A page can only open a link in its own Chrome profile. For an owner the server has a profile for, the server
  // opens the pull request there.
  function serverOpens(url) {
    const m = /^https:\/\/github\.com\/([\w.-]+)\//.exec(url);
    return !!m && (board.link_owners || []).includes(m[1].toLowerCase());
  }
  function openPr(url) {
    if (serverOpens(url)) sendJson({ type: "link", url: url });
    else window.open(url, "_blank", "noopener");
  }

  // Active PRs only: the server sends those gh read as open and not a draft.
  function prChip(all) {
    const shown = all.filter((p) => p.state === "ready" && PR_URL.test(p.url));
    if (!shown.length) return null;
    const checks = shown.map((p) => p.checks);
    const cls = checks.includes("fail") ? "pr-fail" : checks.includes("pending") ? "pr-pending" : "pr-ready";
    const chip = el("span", `chip pr ${cls}`, shown.length === 1 ? `PR #${shown[0].number}` : `${shown.length} PRs`);
    chip.title = shown.map((p) => `${p.repo}#${p.number}: checks ${p.checks || "none"}`).join("\n") +
      "\nClick to open" + (shown.length > 1 ? " the first" : "");
    chip.addEventListener("click", (e) => {
      e.stopPropagation();
      openPr(shown[0].url);
    });
    return chip;
  }

  // --- open PRs: every open PR the board's conversations opened, by group, kept after its conversation ends ---
  const CHECKS = { pass: ["pr-ready", "Checks pass"], fail: ["pr-fail", "Checks fail"],
    pending: ["pr-pending", "Checks running"] };
  const REVIEW = { approved: ["approved", "pr-ready", "Approved"], changes: ["changes", "pr-fail", "Changes requested"],
    required: ["review", "pr-wait", "Waiting for a review"] };
  function prLine(p, row) {
    const d = el("div", "pr-line");
    const [dotCls, dotTitle] = CHECKS[p.checks] || ["pr-none", "No checks"];
    const dot = el("span", `pr-dot ${dotCls}`);
    dot.title = dotTitle;
    d.appendChild(dot);
    const a = el("a", null, `#${p.number}`);
    a.href = p.url;
    a.target = "_blank";
    a.rel = "noopener";
    a.title = `${p.repo}#${p.number}: open it on GitHub`;
    a.addEventListener("click", (e) => {
      if (!serverOpens(p.url)) return;  // the link itself opens it, in this profile
      e.preventDefault();
      sendJson({ type: "link", url: p.url });
    });
    d.appendChild(a);
    d.appendChild(el("span", "repo", String(p.repo).split("/").pop()));
    const who = el("span", row ? "agent link" : "agent", p.agent);
    who.title = row ? "Open its conversation" : "Its conversation is not on the board any more";
    if (row) who.addEventListener("click", () => openRow(row));
    d.appendChild(who);
    if (p.draft) {
      const c = el("span", "chip pr-wait", "draft");
      c.title = "A draft: not ready for review";
      d.appendChild(c);
    }
    const rv = REVIEW[p.review];
    if (rv) {
      const c = el("span", `chip ${rv[1]}`, rv[0]);
      c.title = rv[2];
      d.appendChild(c);
    }
    return d;
  }

  function renderPrs() {
    const list = board.open_prs || {};
    const items = (list.items || []).filter((p) => PR_URL.test(p.url));
    const box = $("prs");
    box.replaceChildren();
    $("prs-title").textContent = `Open PRs (${items.length})`;
    const groups = new Map((board.groups || []).map((g) => [g.key, g]));
    const keys = [...groups.keys(), ...items.map((p) => p.group)].filter((k, i, all) => all.indexOf(k) === i);
    for (const key of keys) {
      const mine = items.filter((p) => p.group === key);
      if (!mine.length) continue;
      const g = groups.get(key);
      const head = el("div", g ? "pr-group link" : "pr-group", key === "outside" ? "Outside tmux" : key);
      head.title = g ? "Open its conversation" : "This orchestrator is not on the board any more";
      if (g) head.addEventListener("click", () => openRow(g.rows[0]));
      box.appendChild(head);
      for (const p of mine) box.appendChild(prLine(p, g && g.rows.find((r) => r.name === p.agent)));
    }
    if (!items.length) box.appendChild(el("div", "empty", "None"));
    if (list.unread) {
      const n = el("div", "pr-note", `${list.unread} more that gh cannot read`);
      n.title = "gh could not read these with its current login, so they may be open, merged or closed";
      box.appendChild(n);
    }
  }
  $("prs-title").addEventListener("click", () => {
    const closed = $("prs-section").classList.toggle("closed");
    $("prs-title").setAttribute("aria-expanded", String(!closed));
    if (closed) localStorage.setItem("board.prsClosed", "1"); else localStorage.removeItem("board.prsClosed");
  });
  if (localStorage.getItem("board.prsClosed")) {
    $("prs-section").classList.add("closed");
    $("prs-title").setAttribute("aria-expanded", "false");
  }
  $("ended-title").addEventListener("click", () => {
    const closed = $("ended-section").classList.toggle("closed");
    $("ended-title").setAttribute("aria-expanded", String(!closed));
    if (closed) localStorage.setItem("board.endedClosed", "1"); else localStorage.removeItem("board.endedClosed");
  });
  if (localStorage.getItem("board.endedClosed")) {
    $("ended-section").classList.add("closed");
    $("ended-title").setAttribute("aria-expanded", "false");
  }

  // --- what is scheduled: a time and a one-line label for each waiting command, wake-up or cron job ---
  function dueText(epoch) {
    const d = new Date(epoch * 1000);
    const time = d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    return d.toDateString() === new Date().toDateString() ? time
      : `${d.toLocaleDateString([], { weekday: "short" })} ${time}`;
  }
  function rowTimers(r) {
    const soon = Date.now() / 1000 - 60;  // one that just ran goes with the next push
    return (Array.isArray(r.timers) ? r.timers : []).filter((t) => t && Number.isFinite(t.due) && t.due > soon);
  }
  const timerLine = (t) => `${dueText(t.due)}${t.repeats ? " (repeats)" : ""}  ${String(t.label || "")}`;
  function timerChip(r) {
    const mine = rowTimers(r);
    if (!mine.length) return null;
    const more = mine.length > 1 ? ` +${mine.length - 1}` : "";
    const chip = el("span", "chip timer", `◷ ${dueText(mine[0].due)}${more}`);
    chip.title = "Scheduled:\n" + mine.map(timerLine).join("\n");
    return chip;
  }
  function allTimers() {
    const out = [];
    for (const r of allRows()) for (const t of rowTimers(r)) out.push({ row: r, t: t });
    return out.sort((a, b) => a.t.due - b.t.due);
  }
  function renderSched() {
    const all = allTimers(), button = $("sched"), list = $("sched-list");
    button.hidden = !all.length;
    if (!all.length) {
      list.hidden = true;
      return;
    }
    button.textContent = `◷ ${all.length} scheduled · next ${dueText(all[0].t.due)}`;
    button.title = "What your conversations have waiting to run. Click for the list.";
    list.replaceChildren();
    for (const { row, t } of all) {
      const item = el("div", "sched-item");
      item.appendChild(el("span", "sched-due", dueText(t.due)));
      const left = t.due - Date.now() / 1000;
      item.appendChild(el("span", "sched-in", left > 0 ? `in ${span(left)}` : "now"));
      item.appendChild(el("span", "sched-who", row.name));
      item.appendChild(el("span", "sched-what", String(t.label || "") + (t.repeats ? " (repeats)" : "")));
      item.title = row.openable ? "Open this conversation" : "";
      item.addEventListener("click", () => { list.hidden = true; openRow(row); });
      list.appendChild(item);
    }
  }
  $("sched").addEventListener("click", (e) => {
    e.stopPropagation();
    const list = $("sched-list");
    list.style.left = `${Math.round($("sched").getBoundingClientRect().left)}px`;
    list.hidden = !list.hidden;
  });
  document.addEventListener("click", (e) => {
    if (!$("sched-list").contains(e.target)) $("sched-list").hidden = true;
  });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") $("sched-list").hidden = true; });

  const when = (epoch) => new Date(epoch * 1000).toLocaleString([],
    { weekday: "short", hour: "2-digit", minute: "2-digit", hour12: false });

  // "2d 6h", "3h 20m", "12m"
  function span(secs) {
    const m = Math.max(0, Math.round(secs / 60)), d = Math.floor(m / 1440), h = Math.floor((m % 1440) / 60);
    return d ? `${d}d ${h}h` : h ? `${h}h ${m % 60}m` : `${m}m`;
  }

  // One limit window: what is left, a bar with a tick for how much of the window has gone by, and the reset.
  const WINDOWS = [["seven_day", "Week", 7 * 86400], ["five_hour", "5h", 5 * 3600]];
  function windowEl(w, label, length) {
    const now = Date.now() / 1000;
    const gone = Math.min(100, Math.max(0, Math.round(100 * (1 - (w.resets_at - now) / length))));
    const ahead = w.used > gone + 5;  // using it faster than the window passes
    const cls = w.used >= 95 ? "u-high" : w.used >= 80 || ahead ? "u-warn" : null;
    const item = el("span", "u-win");
    item.appendChild(el("span", "u-label", label));
    const bar = el("span", "u-bar");
    const fill = el("span", `u-fill ${cls || ""}`);
    fill.style.width = `${w.used}%`;
    const tick = el("span", "u-tick");
    tick.style.left = `${gone}%`;
    bar.append(fill, tick);
    item.append(bar, el("span", cls, `${100 - w.used}% left`),
      el("span", "u-dim", `resets ${when(w.resets_at)} (in ${span(w.resets_at - now)})`));
    item.title = `${w.used}% used, ${gone}% of the ${label === "Week" ? "week" : "5 hours"} gone` +
      (ahead ? ": using it faster than time passes" : "") +
      `.\nAll models together: Claude Code reports no per-model figure, so there is none for Fable alone.` +
      `\nLast reported ${when(w.seen)}.`;
    return item;
  }

  function renderTop() {
    const usage = board.usage || {};
    const u = $("usage");
    u.replaceChildren();
    for (const prof of Object.keys(usage).sort()) {
      const item = el("span", "u-item");
      item.appendChild(el("span", "u-prof", prof === "claude" ? "Claude" : prof));
      for (const [name, label, length] of WINDOWS) {
        if (usage[prof][name]) item.appendChild(windowEl(usage[prof][name], label, length));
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
      el("span", c.prs ? "c-prs" : null, `${c.prs || 0} ${c.prs === 1 ? "PR" : "PRs"} ready`));
    $("auto-order").hidden = !(board.order || []).length;
    renderSched();
  }

  setInterval(() => { if (!dragged) renderTop(); }, 60000);  // keeps "resets in" current between pushes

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

  // --- Rename: the tmux session name, and Claude's own session name when it waits at its prompt. The server
  // checks the name again and decides whether /rename may be typed; the page only asks. ---
  async function submitRename(r, name) {
    try {
      const resp = await fetch("/api/rename", {
        method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ pane: r.pane, name }),
      });
      let data = {};
      try { data = await resp.json(); } catch (e) { /* not JSON: the status line below says it failed */ }
      if (!resp.ok) return note(String(data.error || `Rename failed (${resp.status})`), true);
      if (data.tmux === "unchanged") return note(`Already named ${name}`, false);
      if (data.claude === "renamed") return note(`Renamed to ${name}`, false);
      note(`Renamed the tmux session; type /rename ${name} in the conversation when it is idle` +
        (data.reason ? ` (${data.reason})` : ""), false);
    } catch (e) {
      note("Rename failed: the board is not reachable", true);
    }
  }

  function startRename(d, r, tmuxName) {
    if (renaming) return;
    const body = d.querySelector(".body");
    const input = el("input", "rename-input");
    input.type = "text";
    input.value = tmuxName;
    input.maxLength = 64;
    input.spellcheck = false;
    input.setAttribute("aria-label", "New tmux session name");
    input.title = "Enter to rename, Esc to cancel";
    renaming = input;
    let closed = false;
    const close = () => {
      if (closed) return;
      closed = true;
      renaming = null;
      render();
    };
    input.addEventListener("click", (e) => e.stopPropagation());
    input.addEventListener("keydown", (e) => {
      e.stopPropagation();
      if (e.key === "Escape") { e.preventDefault(); close(); }
      if (e.key !== "Enter" || e.isComposing) return;
      e.preventDefault();
      const name = input.value.trim();
      if (!name || name === tmuxName) return close();
      input.disabled = true;
      submitRename(r, name).finally(close);
    });
    input.addEventListener("blur", () => { if (!input.disabled && document.hasFocus()) close(); });
    body.replaceWith(input);
    input.focus();
    input.select();
  }

  function rowEl(r, busy, tmuxName) {  // busy: how many rows of its group are working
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
    if (r.state === "waiting-agents" && busy) {
      body.appendChild(el("span", "chip busy", `${busy} ${busy === 1 ? "agent" : "agents"} working`));
    }
    if (r.profile && r.profile !== "claude") body.appendChild(el("span", "chip profile", r.profile));
    const chip = prChip(r.prs || []);
    if (chip) body.appendChild(chip);
    const timer = timerChip(r);
    if (timer) body.appendChild(timer);
    d.appendChild(body);
    if (r.resume_button && r.session_id) {
      const b = el("button", null, "Resume");
      b.addEventListener("click", (e) => { e.stopPropagation(); resume(r.session_id); });
      d.appendChild(b);
    }
    if (r.role === "orchestrator" && r.pane && tmuxName) {
      const b = el("button", null, "Rename");
      b.title = "Rename the tmux session and the conversation";
      b.addEventListener("click", (e) => { e.stopPropagation(); startRename(d, r, tmuxName); });
      d.appendChild(b);
    }
    d.addEventListener("click", () => openRow(r));
    return d;
  }

  function endedEl(e) {
    const d = el("div", "ended-row");
    if (e.command) d.title = e.command;
    d.appendChild(el("span", "name", e.title));
    if (e.profile && e.profile !== "claude") d.appendChild(el("span", "chip profile", e.profile));
    const t = new Date(e.ended_at * 1000);
    d.appendChild(el("span", "since", t.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false })));
    const c = el("button", null, "Copy");
    c.addEventListener("click", () => copy(e.command, c));
    d.appendChild(c);
    if (e.role === "orchestrator") {
      const b = el("button", null, "Resume");
      b.addEventListener("click", () => resume(e.session_id));
      d.appendChild(b);
    }
    return d;
  }

  function render() {
    if (dragged || renaming) {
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
      const busy = g.rows.filter((x) => x.state === "working").length;
      for (const r of g.rows) wrap.appendChild(rowEl(r, busy, g.kind === "tmux" ? g.key : null));
      addDrag(wrap);
      groups.appendChild(wrap);
    }
    const ended = $("ended");
    ended.replaceChildren();
    for (const e of board.ended || []) ended.appendChild(endedEl(e));
    if (!(board.ended || []).length) ended.appendChild(el("div", "empty", "None"));
    $("ended-title").textContent = `Ended today (${(board.ended || []).length})`;
    renderPrs();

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
  if (localStorage.getItem("board.shellOpen")) toggleShell(true);
})();
