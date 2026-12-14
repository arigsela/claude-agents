# Conversation Board Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A local web app, in its own window, that lists every Claude Code orchestrator and its agents with live state
(needs-you first), finds new ones by itself, and lets Ari answer any of them in that agent's live tmux terminal.

**Architecture:**
- **Server.** A Python `aiohttp` server on `127.0.0.1` polls every 2 seconds:
  - Claude's per-process session files;
  - `tmux list-panes`;
  - a shared bash state rule (`pane-state.sh`, also used by `agents.sh`);
  - transcript tails, for checkpoint status words only.

  It pushes the resulting tree to the page over a WebSocket.
- **Terminal.** Each page gets one `tmux attach` client in a pseudo-terminal, streamed to xterm.js. Clicking a row
  switches that client to the row's pane.
- **Starting.** A LaunchAgent starts the server at login. `tmux-claude` opens new orchestrators in the board.

**Tech Stack:** Python ≥ 3.11 with `aiohttp`, run by `uv`; pytest and pytest-aiohttp; plain HTML, CSS and JavaScript
with vendored `@xterm/xterm` and `@xterm/addon-fit`; bash 3.2 and tmux ≥ 3.2; launchd.

**Spec:** `docs/superpowers/specs/2026-12-11-conversation-board-design.md` (approved by Ari, 2026-12-11).

## Global Constraints

- macOS. Shell scripts run on `/bin/bash` 3.2: no associative arrays, `mapfile` or `${var,,}`. tmux ≥ 3.2 (tested 3.8).
- Python `requires-python = ">=3.11"`. The only runtime dependency is `aiohttp`; dev dependencies are `pytest` and
  `pytest-aiohttp`.
- The server binds `127.0.0.1` only. Port `18490` by default, overridable with `BOARD_PORT` or `--port`. Never
  `18473` (Harness).
- State directory `~/.claude/board/`, holding `token` (mode `0600`), `board.log` and `board.pid`.
- Profiles:
  - `claude` (`~/.claude`, with the command `claude`) always exists.
  - Extra profiles come from `~/.claude/board/profiles.json`, a local file that is never committed. It is a JSON list
    of `{"name": str, "home": str, "claude_cmd": str}`, where `home` may start with `~/` and `claude_cmd` is a full
    path.
  - If the file is missing or invalid, only `claude` is used, and one line is logged.

- No message text leaves a parser. The API, the page's sidebar and the logs carry names, folders, states, times and
  status words only. Logs never contain screen content or transcript text.
- No change to any profile's `settings.json`. No change to `agent-state-hook.sh`.
- **The repo is public.** Committed files carry no client names, real session names, conversation titles, account
  emails, or `/Users/<name>` paths. Code finds home with `Path.home()` or `$HOME`, and examples and tests use
  made-up names (`orch-a`, `orch-a-agent1`, profile `client`).
- **Leak check before every commit:** `git diff --cached | grep -i -E -f ~/.claude/board/leak-patterns.txt` must print
  nothing. The patterns file is local, created in Task 2 Step 0, and never committed.
- Never commit `docs/plans/conversation-board-handover.md`.
- Never read `~/.harness/auth`, `~/.harness/connections/harness-key.json`, `~/.config/gh/`, `~/.aws/` or `~/.azure/`.
- Never create grouped tmux sessions (`new-session -t`).
- Tests never touch Ari's tmux server. A test that runs real tmux sets `TMUX_TMPDIR` to a short directory made with
  `tempfile.mkdtemp(prefix="bt", dir="/tmp")`, because macOS socket paths are capped at 104 bytes, and unsets `TMUX`
  and `TMUX_PANE`.
- No network requests at runtime. xterm.js is vendored under `static/vendor/xterm/`. Never put files in a folder named
  `lib/`, which the repo `.gitignore` ignores. The web manifest is `manifest.webmanifest`, because `.gitignore`
  ignores `*.manifest`.
- A session file is live only when `TZ=UTC LC_ALL=C ps -o lstart= -p <pid>`, with trailing spaces stripped, equals
  its `procStart`. Both are UTC, for example `Fri Dec 11 13:29:47 2026`.
- Work happens on branches in git worktrees. The main checkout at `~/git/claude-agents` is live, because
  `~/.claude/skills/tmux-orchestrator` symlinks into it. Never edit it, and never switch its branch.
- Commit, push, PR and LaunchAgent steps marked **(Ari's yes)** wait for Ari's own yes in this conversation.
- Commit messages end with the session's `Co-Authored-By` and `Claude-Session` trailers.
- Every command given to Ari is a copy-ready block with full absolute paths.

## Review Focus

1. **No tmux server running** (`tmux list-panes -a` fails with "no server running"): the board shows an empty tree,
   with no error. Tested in Task 5.
2. **A pane closes between `list-panes` and `pane-state.sh`:** that pane reads `dead` or drops out. The poll loop keeps
   running. Tested in Tasks 5, 8 and 9.
3. **A transcript whose last line is half written,** or one over 100 MB: the status-word parser skips lines that don't
   parse and reads only the file's tail. Tested in Task 6.
4. **Titles with spaces, quotes or `:` and `.`** (for example `Weekly report: draft v2.1`): resume
   commands are shell-quoted, and the tmux session names are made safe. Tested in Task 7.
5. **The page reconnects after the server restarts** (launchd `KeepAlive`, or the laptop waking): a new WebSocket gets
   the full board at once, and two windows each get their own tmux client. Tested in Tasks 9 and 10.

---

## File Structure

```
skills/tmux-orchestrator/
  scripts/pane-state.sh        NEW  the one state rule: dead|shell|trust|permission|question|working|idle
  scripts/agents.sh            MOD  sources pane-state.sh; refuses at "question"; spawn prompts start "Orchestrator: "
  scripts/tmux-claude.sh       MOD  opens new sessions in the board when it runs; --attach keeps today's behaviour
  README.md, SKILL.md          MOD  how to open the board; the new state
  board/
    pyproject.toml, uv.lock
    board.sh                   launcher: open [session] | ping | start | stop | status | install | uninstall
    src/board/
      __init__.py
      __main__.py              python -m board [--port N]
      config.py                Profile, profiles(home), STATE_DIR, DEFAULT_PORT, SCRIPTS_DIR
      sessions.py              live session files
      tmuxdata.py              list_panes, pane_states (runs pane-state.sh)
      checkpoint.py            last status word of a transcript
      ended.py                 conversations ended today, resume commands
      model.py                 states, tree, order, seen/badge, JSON (pure)
      collect.py               one poll: sources -> model.Board
      auth.py                  token, cookie, Host/Origin checks
      term.py                  TmuxClient: tmux attach in a pty
      resume.py                resume an orchestrator conversation (tmux respawn-pane / new-session)
      server.py                aiohttp app: routes, WebSocket, poll loop
    static/
      index.html  app.js  style.css  sw.js  offline.html  manifest.webmanifest  icon-192.png  icon-512.png
      vendor/xterm/  xterm.js  xterm.css  addon-fit.js  LICENSE-xterm  VERSIONS
    tests/
      conftest.py  fakebin/{tmux,pgrep,ps}  fixtures/...
      test_pane_state.py test_agents_sh.py test_sessions.py test_tmuxdata.py test_checkpoint.py
      test_ended.py test_model.py test_collect.py test_auth.py test_server.py test_term.py test_resume.py
      test_board_sh.py test_tmux_claude.py
```

---

### Task 1: Ship the pending tmux-orchestrator changes as their own PR (Ari's yes)

The main checkout has uncommitted changes the board depends on: the `-n` session names, the status-word default prompt
and `handover-template.md`. They ship first, without touching the live checkout.

**Files:**
- Modify, in a new worktree: `skills/tmux-orchestrator/{README.md,SKILL.md,scripts/agents.sh,scripts/tmux-claude.sh}`
- Create, in the same worktree: `skills/tmux-orchestrator/handover-template.md`

- [ ] **Step 1: Create the worktree from `main`**

```bash
git -C ~/git/claude-agents worktree add ~/git/claude-agents/.claude/worktrees/tmo-names -b feat/tmux-orchestrator-names main
```

- [ ] **Step 2: Copy the five files from the main checkout into the worktree**

Copy `README.md`, `SKILL.md`, `handover-template.md`, `scripts/agents.sh` and `scripts/tmux-claude.sh` from
`~/git/claude-agents/skills/tmux-orchestrator/` to the same paths under the worktree.

- [ ] **Step 3: Check the copy**

Run: `diff -r ~/git/claude-agents/skills/tmux-orchestrator ~/git/claude-agents/.claude/worktrees/tmo-names/skills/tmux-orchestrator`

Expected: no output.

Run: `bash -n ~/git/claude-agents/.claude/worktrees/tmo-names/skills/tmux-orchestrator/scripts/agents.sh`

Expected: exit 0.

- [ ] **Step 4: Commit, push and open the PR (Ari's yes)**

Run Task 2 Step 0 first, so the leak patterns exist, then run the leak check on the worktree's staged diff: it must
print nothing. Show Ari `git -C <worktree> diff --stat main` and the PR title,
`feat(tmux-orchestrator): name sessions with -n, status words, handover template`. Commit, push and open the PR only
after his yes. The body is written with work-voice.

---

### Task 2: Board worktree, spec and plan

**Files:**
- Create: `docs/superpowers/specs/2026-12-11-conversation-board-design.md`, copied from the main checkout
- Create: `docs/superpowers/plans/2026-12-11-conversation-board.md`, copied from the main checkout

- [ ] **Step 0: Create the local files that stay out of git** (do this before Task 1's commit)
  - `~/.claude/board/profiles.json`: one entry for Ari's second profile. Its home is that profile's folder in `~`,
    and its `claude_cmd` is the full path of that profile's launcher in `~/.claude/bin/`. Copy both from
    `~/.zshrc`.
  - `~/.claude/board/leak-patterns.txt`: one extended regex per line. It holds:
    - the client's name and email domain;
    - `@gmail\.com`;
    - `/Users/<Ari's user name>`;
    - the names of Ari's live tmux sessions on the day of the build (`tmux list-sessions -F '#{session_name}'`),
      except generic ones such as `conversation-board`.
  - Both files are mode `0600`. Neither is printed in chat or written to a commit.

- [ ] **Step 1: Create the board worktree from Task 1's branch**

```bash
git -C ~/git/claude-agents worktree add ~/git/claude-agents/.claude/worktrees/conversation-board -b feat/conversation-board feat/tmux-orchestrator-names
```

- [ ] **Step 2: Copy the spec and the plan into the worktree, then commit them on the branch**

```bash
git add docs/superpowers/specs/2026-12-11-conversation-board-design.md docs/superpowers/plans/2026-12-11-conversation-board.md
git commit -m "docs: conversation board design and plan"
```

From here, every path is relative to the board worktree, and `B=skills/tmux-orchestrator/board`.

---

### Task 3: One state rule in `pane-state.sh`, used by `agents.sh`

**Files:**
- Create: `skills/tmux-orchestrator/scripts/pane-state.sh`
- Modify: `skills/tmux-orchestrator/scripts/agents.sh`: replace the body of `pane_state()` (`pane_state() {` through
  its closing brace) with a `source` of `pane-state.sh`. Add `question` next to `trust|permission` in `cmd_send`,
  `cmd_stop` and `usage`, and to the `watch` regex `^(idle|permission|trust|shell|dead)$`.
- Create: `$B/pyproject.toml`
  - `name = "conversation-board"`, `requires-python = ">=3.11"`, `dependencies = ["aiohttp>=3.10"]`
  - `[dependency-groups] dev = ["pytest>=8", "pytest-aiohttp>=1.0"]`
  - hatchling, with `packages = ["src/board"]`, the same shape as `pr-triage/pyproject.toml`
  - `uv.lock`
  - an empty `$B/src/board/__init__.py`, so the project builds
- Create: `$B/tests/conftest.py`, with three fixtures:
  - `fake_tmux`: puts `tests/fakebin` first on `PATH` and gives each test its own `FAKE_TMUX_DIR`;
  - `isolated_tmux`: a private tmux server through `TMUX_TMPDIR`, with `TMUX` and `TMUX_PANE` unset. It yields a
    helper with `.run(*args) -> str`, and kills the server afterwards;
  - `isolated_tmux_empty`: the same, with no server started.
- Create: `$B/tests/fakebin/{tmux,pgrep,ps}`, `$B/tests/fixtures/screens/*.txt`
- Test: `$B/tests/test_pane_state.py`

**Interfaces:**
- Produces:
  - `pane-state.sh <pane_id>[=<claude_status>] ...` prints one line `<pane_id>\t<state>` per argument, in argument
    order. `<state>` is one of `dead shell trust permission question working idle`, and it always exits 0.
  - When `=<claude_status>` is given (it may be empty), the script uses that value. Otherwise it finds the live session
    file whose `tmux` ends in `.<pane_id>`, and uses its `status`.
    - The folders searched are `$CLAUDE_SESSION_DIRS` when it is set, a space-separated list. Otherwise they are
      `$HOME/.claude/sessions` plus `<home>/sessions` for each profile in `~/.claude/board/profiles.json`, read with
      `jq`, with a leading `~/` in `home` expanded.
    - One `jq` call covers all the files.
    - Liveness follows the Global Constraints rule.
  - Sourced, the script defines `pane_state <pane_id> [claude_status]`, which prints the state, and runs nothing.
    Main runs only when `[ "${BASH_SOURCE[0]}" = "$0" ]`.

**Rule order.** The first match wins. Rules 1 to 5 and 7 to 9 are today's `agents.sh` rules, kept as they are.

1. `#{pane_dead}` is `1`: `dead`.
2. The command is a shell and `pgrep -P <pane_pid>` finds nothing: `shell`.
3. The trust patterns: `trust`.
4. The permission patterns: `permission`.
5. The question-form patterns from Step 1: `question`.
6. `@state` is `needs-you`: `permission`.
7. The Claude status is `busy`: `working`. This rule is new.
8. `@state` is `done`: `idle`.
9. `@state` is `working`: `idle` if the screen shows `Interrupted · What should Claude do`, otherwise `working`.
10. Spinner patterns: `working`. Anything else: `idle`.

- [ ] **Step 1: Capture a real question form for the fixture**
  1. Start a scratch Claude on a private tmux server, in an already-trusted folder:

     ```bash
     TMUX_TMPDIR=/tmp/btq tmux new-session -d -s q -c ~/git/claude-agents "claude 'Use AskUserQuestion to ask me to pick red or blue. Nothing else.'"
     ```

  2. Wait for the form to appear.
  3. Save the screen with `TMUX_TMPDIR=/tmp/btq tmux capture-pane -p -J -t q > $B/tests/fixtures/screens/question.txt`.
  4. Kill that server with `TMUX_TMPDIR=/tmp/btq tmux kill-server`. This server is private, not Ari's.

  - Cut the file down to the form's own lines, from the question to the last option. The header above it can show
    the account email and org.
  - Run the leak check on the file.
  - Pick the line that only the form shows, and write the `question` pattern from it. Note in the commit message that
  elicitation dialogs are covered only if they show the same line.

- [ ] **Step 2: Write the fake commands and the failing tests**
  - `fakebin/tmux` answers `display -p -t <id> '#{pane_dead}'`, `'#{pane_current_command}'` and `'#{pane_pid}'`,
    `capture-pane -p -J -t <id>` and `show -pv -t <id> @state`. It reads them from `$FAKE_TMUX_DIR/<id>/{dead,cmd,pid,
    screen,state}`.
  - `fakebin/pgrep` exits 0 only if `$FAKE_TMUX_DIR/children-<pid>` exists.
  - `fakebin/ps` prints `$FAKE_TMUX_DIR/lstart-<pid>`.
  - Fixture screens: `idle.txt`, `spinner.txt`, `permission.txt`, `trust.txt`, `interrupted.txt` and `question.txt`.
    Type the first five from the patterns in today's `pane_state`.

```python
@pytest.mark.parametrize("setup, expected", [
    ({"dead": "1"}, "dead"),
    ({"cmd": "zsh", "children": False}, "shell"),
    ({"screen": "trust.txt"}, "trust"),
    ({"screen": "permission.txt", "state": "working"}, "permission"),
    ({"screen": "question.txt"}, "question"),
    ({"state": "needs-you"}, "permission"),
    ({"state": "done", "claude_status": "busy"}, "working"),
    ({"state": "done"}, "idle"),
    ({"state": "working", "screen": "interrupted.txt"}, "idle"),
    ({"state": "working"}, "working"),
    ({"screen": "spinner.txt"}, "working"),
    ({"screen": "idle.txt"}, "idle"),
])
def test_rule_order(fake_tmux, setup, expected): ...      # runs: bash pane-state.sh %1=<claude_status or "">

def test_session_file_lookup_uses_live_file_only(fake_tmux, tmp_path):
    # two files claim %1: a stale one (lstart mismatch, status busy) and a live one (status idle); state "done"
    assert run_pane_state("%1") == "%1\tidle"

def test_many_panes_keep_order_and_missing_pane_is_dead(fake_tmux): ...   # "%9" unknown to fake tmux -> "%9\tdead"

def test_sourcing_defines_function_without_output(): ...  # bash -c 'source pane-state.sh; type pane_state' prints nothing else
```

- [ ] **Step 3: Run the tests and confirm they fail**

Run: `uv run --project $B pytest $B/tests/test_pane_state.py -v`

Expected: FAIL, because `pane-state.sh` doesn't exist yet.

- [ ] **Step 4: Write `pane-state.sh`, then make `agents.sh` source it**

  - An unknown pane id means `tmux display` fails. Treat that failure as `dead`.
  - Add `question` everywhere `agents.sh` treats `permission` as "the user must answer".

- [ ] **Step 5: Run the tests, then check `agents.sh` against a live session without changing anything**

Run: `uv run --project $B pytest $B/tests/test_pane_state.py -v`

Expected: PASS.

Run (read-only against Ari's tmux): `ORCH_PANE=%3 bash skills/tmux-orchestrator/scripts/agents.sh status`

Expected: the same columns as the main checkout's `agents.sh status` for the same pane, and STATE values from the new
set.

- [ ] **Step 6: Commit**

```bash
git add skills/tmux-orchestrator/scripts/pane-state.sh skills/tmux-orchestrator/scripts/agents.sh skills/tmux-orchestrator/board
git commit -m "feat(tmux-orchestrator): one pane state rule in pane-state.sh, question forms, busy beats stale done"
```

---

### Task 4: Spawn prompts start with `Orchestrator: `

**Files:**
- Modify: `skills/tmux-orchestrator/scripts/agents.sh`, in `cmd_spawn`. After `[ -n "$prompt" ] || prompt=...`, add a
  `Orchestrator: ` prefix unless the prompt already starts with it.
- Modify: `skills/tmux-orchestrator/SKILL.md`, in Launching agents. Add one line: spawn and `--prompt` text gets the
  `Orchestrator:` prefix, so the hook records `@from=orchestrator`.
- Test: `$B/tests/test_agents_sh.py`

- [ ] **Step 1: Write the failing test**

```python
def test_spawn_prompt_is_prefixed(isolated_tmux):         # real tmux on a private TMUX_TMPDIR, AGENT_CMD=echo
    out = spawn("a1", "/tmp", prompt=None)                # ORCH_PANE=<pane of the private session>
    assert tmux_show_pane_opt("a1", "@prompt").startswith("Orchestrator: Read HANDOVER.md")

def test_custom_prompt_prefixed_once(isolated_tmux):
    spawn("a2", "/tmp", prompt="Orchestrator: do X")
    assert tmux_show_pane_opt("a2", "@prompt") == "Orchestrator: do X"
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `uv run --project $B pytest $B/tests/test_agents_sh.py -v`

Expected: FAIL. `@prompt` starts with `Read HANDOVER.md`.

- [ ] **Step 3: Add the prefix in `cmd_spawn`, and the line in `SKILL.md`**

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `uv run --project $B pytest $B/tests/test_agents_sh.py -v`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add skills/tmux-orchestrator/scripts/agents.sh skills/tmux-orchestrator/SKILL.md skills/tmux-orchestrator/board/tests/test_agents_sh.py
git commit -m "feat(tmux-orchestrator): spawn prompts carry the Orchestrator: prefix so @from is right"
```

---

### Task 5: Board package, live sessions and tmux panes

**Files:**
- Create: `$B/src/board/{config.py,sessions.py,tmuxdata.py}`. The `pyproject.toml` comes from Task 3.
- Test: `$B/tests/test_sessions.py`, `$B/tests/test_tmuxdata.py`, `$B/tests/fixtures/sessions/{claude,client}/*.json, $B/tests/fixtures/profiles.json`

**Interfaces:**
- Produces (`config.py`):
  - `Profile(name: str, home: Path, claude_cmd: str)`, a frozen dataclass.
  - `profiles(home: Path, config: Path | None = None) -> list[Profile]`. It returns `claude` (`home/.claude`,
    `"claude"`), then the entries of `config`, which defaults to `home/".claude/board/profiles.json"`. A leading `~/`
    in `home` is expanded against `home`. Bad entries are skipped.
  - `STATE_DIR = Path.home()/".claude/board"`, `DEFAULT_PORT = 18490`.
  - `SCRIPTS_DIR = Path(__file__).resolve().parents[3]/"scripts"`.
- Produces (`sessions.py`):
  - `LiveSession(pid: int, session_id: str, name: str, cwd: str, status: str, profile: str, tmux_session: str | None,
    pane_id: str | None, status_updated_ms: int)`, a frozen dataclass.
  - `parse_tmux_field(value: str) -> tuple[str, str] | None`. It turns `"orch-a:@3.%6"` into
    `("orch-a", "%6")`.
  - `proc_start_utc(pid: int) -> str | None`.
  - `read_live_sessions(profiles: list[Profile], proc_start=proc_start_utc) -> list[LiveSession]`. It skips files
    that don't parse.
- Produces (`tmuxdata.py`):
  - `Pane(pane_id, session, window_id, window_index: int, pane_index: int, agent: str | None, state: str | None,
    from_: str | None, since: str | None, title: str, dead: bool, command: str, path: str)`, a frozen dataclass.
  - `list_panes() -> list[Pane]`. It runs `tmux list-panes -a -F` with tab-separated fields, and returns `[]` on any
    tmux error.
  - `pane_states(claude_status: dict[str, str]) -> dict[str, str]`. It runs `SCRIPTS_DIR/pane-state.sh` once with one
    `%id=<status>` argument per pane, and returns `{}` on error.

- [ ] **Step 1: Write the failing tests**

```python
def test_parse_tmux_field():
    assert parse_tmux_field("orch-a:@3.%6") == ("orch-a", "%6")
    assert parse_tmux_field("") is None

def test_live_only_when_start_matches(tmp_home):           # fixtures: 28020 live, 1121 stale (pid reused)
    live = read_live_sessions(profiles(tmp_home), proc_start=fake_starts({28020: "Fri Dec 11 13:29:47 2026",
                                                                          1121: "Fri Dec 11 07:00:00 2026"}))
    assert [s.pid for s in live] == [28020]

def test_extra_profile_from_config_and_outside_tmux(tmp_home):     # fixture profiles.json: "client" -> ~/.claude-client
    live = read_live_sessions(profiles(tmp_home), proc_start=all_live)
    assert {s.profile for s in live} == {"claude", "client"}

def test_missing_or_bad_profiles_json_means_claude_only(tmp_home): ...
    assert any(s.tmux_session is None and s.pane_id is None for s in live)

def test_bad_json_skipped(tmp_home): ...

def test_list_panes_no_server(isolated_tmux_empty):         # Review Focus 1
    assert list_panes() == []

def test_list_panes_reads_options(isolated_tmux):           # set @agent/@state/@from/@since on a private server
    p = next(p for p in list_panes() if p.agent == "agent1")
    assert (p.state, p.from_, p.since) == ("done", "orchestrator", "08:29")

def test_pane_states_vanished_pane(isolated_tmux):          # Review Focus 2
    assert pane_states({"%999": ""}) == {"%999": "dead"}
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `uv run --project $B pytest $B/tests/test_sessions.py $B/tests/test_tmuxdata.py -v`

Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Write `config.py`, `sessions.py` and `tmuxdata.py` to the signatures above**

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `uv run --project $B pytest $B/tests/test_sessions.py $B/tests/test_tmuxdata.py -v`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add skills/tmux-orchestrator/board
git commit -m "feat(board): discover live Claude sessions and tmux panes"
```

---

### Task 6: Last checkpoint status word

**Files:**
- Create: `$B/src/board/checkpoint.py`
- Test: `$B/tests/test_checkpoint.py`, `$B/tests/fixtures/transcripts/*.jsonl` (synthetic text only)

**Interfaces:**
- Produces:
  - `STATUS_WORDS = ("DONE", "NEEDS_YES", "NEEDS_CONTEXT", "BLOCKED")`
  - `find_transcript(profile_home: Path, session_id: str) -> Path | None`, which globs
    `projects/*/<session_id>.jsonl`.
  - `last_status_word(path: Path, tail_bytes: int = 262144) -> str | None`
  - `class WordCache`, with `get(path: Path) -> str | None`. It recomputes only when `(st_mtime_ns, st_size)`
    changes.

**Rule:**
1. Read the last `tail_bytes` of the file, drop the first, partial line, and parse each line. Skip lines that don't
   parse.
2. The *last turn* is every `type == "assistant"` record with `isSidechain` false after the last `type == "user"`
   record whose `message.content` is a string, or a list holding a `text` block.
3. If the last turn has a `tool_use` named `SendMessage`, take the last one's `input.message`. Otherwise take the last
   `text` block.
4. Take its first non-empty line, strip leading whitespace and the characters `*#>` and backticks, and match
   `^(DONE|NEEDS_YES|NEEDS_CONTEXT|BLOCKED)\b`.
5. Return only the matched word.

- [ ] **Step 1: Write the failing tests**

```python
def test_word_from_sendmessage(): assert last_status_word(fx("sendmessage_needs_yes.jsonl")) == "NEEDS_YES"
def test_word_from_printed_block(): assert last_status_word(fx("printed_done.jsonl")) == "DONE"
def test_bold_word(): assert last_status_word(fx("bold_blocked.jsonl")) == "BLOCKED"        # "**BLOCKED** ..."
def test_newer_user_prompt_clears_word(): assert last_status_word(fx("done_then_user.jsonl")) is None
def test_sendmessage_beats_later_text(): assert last_status_word(fx("send_then_text.jsonl")) == "NEEDS_CONTEXT"
def test_truncated_last_line(): assert last_status_word(fx("truncated.jsonl")) == "DONE"     # Review Focus 3
def test_reads_only_tail(tmp_path):                                                          # Review Focus 3
    big = write_big_transcript(tmp_path, mb=120, last_word="DONE")
    with count_bytes_read() as n: assert last_status_word(big) == "DONE"
    assert n.value <= 262144 + 4096
def test_only_word_returned(): assert last_status_word(fx("printed_done.jsonl")) in STATUS_WORDS + (None,)
def test_cache_recomputes_on_change(tmp_path): ...
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `uv run --project $B pytest $B/tests/test_checkpoint.py -v`

Expected: FAIL.

- [ ] **Step 3: Write `checkpoint.py` to the rule above**

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `uv run --project $B pytest $B/tests/test_checkpoint.py -v`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add skills/tmux-orchestrator/board
git commit -m "feat(board): read the last checkpoint status word, nothing else"
```

---

### Task 7: Conversations ended today, and their resume commands

**Files:**
- Create: `$B/src/board/ended.py`
- Test: `$B/tests/test_ended.py`, `$B/tests/fixtures/projects/...` (synthetic)

**Interfaces:**
- Consumes: `Profile`, `profiles()` (Task 5).
- Produces:
  - `Ended(session_id: str, profile: str, title: str, cwd: str, ended_at: float, role: str, command: str)`, a frozen
    dataclass. `role` is `"orchestrator"` or `"agent"`.
  - `tmux_safe_name(title: str) -> str`. Every character outside `[A-Za-z0-9_-]` becomes `-`, runs of `-` collapse to
    one, the ends are trimmed, and an empty result becomes `"resumed"`.
  - `orchestrator_command(e: Ended, claude_cmd: str) -> str`. It returns
    `TMUX_CLAUDE_CMD=<quoted "<claude_cmd> --resume <id>"> tmux-claude <safe title> <quoted cwd>`.
  - `agent_command(e: Ended, claude_cmd: str, orch_pane: str | None, agent: str | None) -> str`. With `orch_pane`
    and `agent` it returns `ORCH_PANE=<orch_pane> bash
    <Path.home()>/.claude/skills/tmux-orchestrator/scripts/agents.sh restart <agent>`, with the home computed at
    run time. Otherwise it returns
    `cd <quoted cwd> && <claude_cmd> --resume <id>`.
  - `ended_today(profiles: list[Profile], live_ids: set[str], now: datetime) -> list[Ended]`. It returns them newest
    first.
  - Every value goes through `shlex.quote`.
  - `Ended.command` from `ended_today` is `orchestrator_command` for orchestrators, and `agent_command` with no pane
    for agents. Task 8 replaces it for rows whose pane still exists.

**Rules:**
- **Which conversations count:**
  - top-level `projects/*/*.jsonl` only;
  - `mtime` at or after local midnight of `now`;
  - `session_id` (the file stem) not in `live_ids`;
  - the first record that has an `entrypoint` has `"cli"`.
- **Reading cheaply:** only parse lines that contain `"custom-title"`, `"cwd"` or `"entrypoint"`, using a substring
  test before `json.loads`. Cache by `(path, mtime_ns)`.
- **Title:** the last `custom-title` record's `customTitle`, otherwise the basename of `cwd`.
- **Role:** `agent` if another title, live or ended today, is a proper prefix followed by `-`. Otherwise
  `orchestrator`.
- **Step 0, before anything else:** run `claude -p "say ok"` once in a scratch folder. Check that its transcript's
  `entrypoint` is not `"cli"`, and pin the value you see in a fixture.

- [ ] **Step 1: Write the failing tests**

```python
def test_today_only_and_not_live(projects): assert [e.title for e in ended_today(P, {"live-id"}, NOW)] == ["orch-a", "orch-a-agent1"]
def test_headless_excluded(projects): assert "headless" not in titles(ended_today(P, set(), NOW))
def test_title_falls_back_to_folder(projects): ...
def test_roles(projects): assert role_of("orch-a-agent1") == "agent" and role_of("orch-a") == "orchestrator"
def test_extra_profile_uses_its_command(projects, tmp_home):      # fixture claude_cmd: <tmp_home>/bin/claude-client
    assert f"{tmp_home}/bin/claude-client --resume" in client_entry.command
def test_odd_titles_quoted():                                                  # Review Focus 4
    assert tmux_safe_name("Weekly report: draft v2.1") == "Weekly-report-draft-v2-1"
    cmd = orchestrator_command(Ended("id1", "claude", "it's: a.b", "/tmp/a b", 0, "orchestrator", ""), "claude")
    assert shlex.split(cmd)[-1] == "/tmp/a b" and "it-s-a-b" in cmd
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `uv run --project $B pytest $B/tests/test_ended.py -v`

Expected: FAIL.

- [ ] **Step 3: Write `ended.py`**

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `uv run --project $B pytest $B/tests/test_ended.py -v`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add skills/tmux-orchestrator/board
git commit -m "feat(board): conversations ended today with copy-ready resume commands"
```

---

### Task 8: The model (states, tree, order, badge) and one poll

**Files:**
- Create: `$B/src/board/model.py` (pure), `$B/src/board/collect.py`
- Test: `$B/tests/test_model.py`, `$B/tests/test_collect.py`

**Interfaces:**
- Consumes: `LiveSession`, `Pane`, `Ended`, `pane_states()`, `WordCache`, `find_transcript()`, `ended_today()`.
- Produces (`model.py`):
  - `State`, a `str` Enum in sort order: `NEEDS_YOU = "needs-you"`, `YOUR_TURN = "your-turn"`,
    `WORKING = "working"`, `WAITING_ORCH = "waiting-orchestrator"`, `ENDED = "ended"`.
  - `board_state(pane_state: str, from_: str | None, role: str) -> State`:
    - `trust`, `permission` and `question` give `NEEDS_YOU`;
    - `working` gives `WORKING`;
    - `dead` and `shell` give `ENDED`;
    - `idle` gives `YOUR_TURN` for `role == "orchestrator"`, for `role == "outside"`, and for an agent with
      `from_ != "orchestrator"`. It gives `WAITING_ORCH` for an agent with `from_ == "orchestrator"`.
  - `outside_state(status: str) -> State`: `busy` gives `WORKING`, anything else `YOUR_TURN`.
  - `Row(key, name, title, cwd, profile, role, state: State, since: str | None, word: str | None,
    pane: str | None, session: str | None, openable: bool, resume_command: str | None, resume_button: bool,
    session_id: str | None)`, a dataclass. `key` is the pane id, or `pid:<pid>` outside tmux.
  - `Group(key: str, kind: str, rows: list[Row])`, where `rows[0]` is the root. `kind` is `"tmux"` or `"outside"`.
  - `Board(groups: list[Group], ended: list[Ended])`.
  - `build_board(live, panes, states, words, ended, claude_cmds: dict[str, str]) -> Board`. `words` maps a session id
    to a word.
  - `class Seen` with `mark(row: Row)` and `unseen(row: Row) -> bool`. The token is `f"{row.state}:{row.since}"`.
  - `badge(board: Board, seen: Seen) -> int`
  - `to_json(board: Board, seen: Seen) -> dict`, with the keys `groups`, `ended` and `badge`. Each row also gets an
    `unseen` field.
- Produces (`collect.py`):
  - `collect(home: Path, now: datetime, words: WordCache) -> Board`. It calls the sources in order and catches each
    source's exception: a failing source contributes nothing and logs one line, with no content.

**Tree rules** (from the spec):
- **Which panes become rows:** panes that hold a live session, plus panes with `@agent` set.
- **Which tmux sessions become groups:** sessions with at least one row.
- **The root row** is the pane with `@agent == "orchestrator"`. Otherwise it's the live-Claude pane with the lowest
  `(window_index, pane_index)`. Otherwise it's the session's first pane, as `ENDED`.
- **Names:** a live row's `title` is the session file's `name`. A dead row's `title` is `<session>` for the root and
  `<session>-<@agent>` for an agent. A row's `name` is `@agent` when set (and not `orchestrator`), otherwise `title`.
- **Ended rows:**
  - An `Ended` whose `title` equals a dead row's `title` is attached to that row, through `session_id` and the resume
    fields, and removed from `board.ended`.
  - A dead root gets `resume_button=True`, with `orchestrator_command`.
  - A dead agent gets `agent_command(..., orch_pane=root.pane, agent=name)`.
- **Outside tmux:** one group, `"outside"`, with every live session that has no pane. Those rows have
  `openable=False`.
- **Order:**
  - Groups go by most urgent row state, then oldest `since`, then `key`.
  - Rows in a group go root first, then agents by state, then `since`, then `name`.
  - The `outside` group sorts by the same rule.
- **Badge:** count the rows in state `NEEDS_YOU`, plus the rows in state `YOUR_TURN` that are `unseen`.

- [ ] **Step 1: Write the failing tests**

```python
def test_board_state_table(): ...  # one assert per mapping above, including agent/orchestrator/outside idle
def test_root_without_agent_option(): ...          # orch-b: one live pane, no @agent -> root, YOUR_TURN
def test_tree_and_titles(): ...                     # orch-a root + agent1; agent row name "agent1"
def test_needs_you_group_sorts_first(): ...
def test_spawned_agent_idle_waits_on_orchestrator(): assert row("agent1").state is State.WAITING_ORCH
def test_dead_root_gets_resume_button_and_ended_entry_removed(): ...
def test_dead_agent_gets_agents_sh_restart_command(): ...
def test_outside_group_not_openable(): ...
def test_badge_counts_needs_you_and_unseen_your_turn():
    b = build_board(...); s = Seen()
    assert badge(b, s) == 3
    s.mark(row_of(b, "%4")); assert badge(b, s) == 2
    # state change re-arms: same key, new since
    b2 = build_board(... since="09:10" for %4 ...); assert badge(b2, s) == 3
def test_to_json_has_no_text_fields(): assert set(row_json) == ROW_KEYS     # names, states, times, words only
def test_collect_survives_failing_source(monkeypatch): ...                  # Review Focus 2: pane_states raises -> Board still built
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `uv run --project $B pytest $B/tests/test_model.py $B/tests/test_collect.py -v`

Expected: FAIL.

- [ ] **Step 3: Write `model.py` and `collect.py`**

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `uv run --project $B pytest $B/tests/test_model.py $B/tests/test_collect.py -v`

Expected: PASS.

- [ ] **Step 5: Print the live board as a sanity check, without the server**

Run: `uv run --project $B python -c 'import json,datetime,pathlib; from board.collect import collect; from board.checkpoint import WordCache; from board.model import to_json, Seen; print(json.dumps(to_json(collect(pathlib.Path.home(), datetime.datetime.now(), WordCache()), Seen()), indent=1))'`

Expected:
- every orchestrator running at the time appears, with its agents;
- an `outside` group holds the non-tmux conversations;
- no field holds message text.

- [ ] **Step 6: Commit**

```bash
git add skills/tmux-orchestrator/board
git commit -m "feat(board): states, orchestrator tree, order and badge"
```

---

### Task 9: Server: auth, routes, poll loop and board push

**Files:**
- Create: `$B/src/board/auth.py`, `$B/src/board/server.py`, `$B/src/board/__main__.py`
- Test: `$B/tests/test_auth.py`, `$B/tests/test_server.py`

**Interfaces:**
- Consumes: `collect()`, `to_json()`, `Seen`, `badge()`.
- Produces (`auth.py`):
  - `load_or_create_token(state_dir: Path) -> str`. It uses `secrets.token_urlsafe(32)`, writes the file `0600`, and
    reuses an existing file.
  - `COOKIE = "board_auth"`, `COOKIE_MAX_AGE = 30 * 24 * 3600`.
  - `host_ok(request, port: int) -> bool`. The `Host` must be exactly `127.0.0.1:<port>`.
  - `origin_ok(request, port: int) -> bool`. The `Origin` must be exactly `http://127.0.0.1:<port>`.
  - `authed(request, token: str) -> bool`. Either the cookie or `Authorization: Bearer <token>` must match, checked
    with `hmac.compare_digest`.
- Produces (`server.py`):
  - `make_app(token: str, port: int, collect_fn, poll_seconds: float = 2.0) -> web.Application`
  - `main(argv: list[str] | None = None)`, which reads `--port`, with `BOARD_PORT` as the default.

**Routes:**
- **Every request:** a bad Host gets 421.
- **Public:**
  - `GET /healthz` returns `ok`.
  - `GET /login?t=<token>`: if the token matches, it sets the cookie (`HttpOnly`, `SameSite=Strict`, `Max-Age`
    `COOKIE_MAX_AGE`, `Path=/`) and returns 302 to `/`. Otherwise it returns 403 with a page that names `board.sh
    open`.
  - `/manifest.webmanifest`, `/sw.js`, `/offline.html`, `/static/*`.
- **Need `authed`:**
  - `GET /`
  - `GET /api/board`, which returns the JSON snapshot.
  - `POST /api/open {"session": str}` and `POST /api/resume {"session_id": str}`, in Task 10.
  - `GET /ws`.
- **Cookie-authenticated POSTs and WebSocket upgrades** also need `origin_ok`. Bearer requests from `board.sh` don't.

**WebSocket:**
- **Text frames** are JSON.
  - Server to page: `{"type": "board", "board": <to_json>}`, sent on connect and on every change, and
    `{"type": "focus", "pane": "%6"}`.
  - Page to server: `{"type": "open", "pane": "%6"}`, `{"type": "resize", "cols": int, "rows": int}` and
    `{"type": "resume", "session_id": str}`.
- **Binary frames** are terminal bytes, handled in Task 10.

**Poll loop:**
- It runs `collect_fn` in `asyncio.to_thread` every `poll_seconds`.
- It broadcasts only when the JSON changed, and survives any exception by logging one line.

- [ ] **Step 1: Write the failing tests**

```python
def test_token_created_0600_and_reused(tmp_path): ...
async def test_bad_host_421(client): assert (await client.get("/healthz", headers={"Host": "evil.com"})).status == 421
async def test_root_needs_cookie(client): assert (await client.get("/", allow_redirects=False)).status in (401, 403)
async def test_login_sets_cookie_and_redirects(client): ...       # Set-Cookie has HttpOnly, SameSite=Strict, Max-Age=2592000
async def test_bad_token_403(client): ...
async def test_ws_rejects_wrong_origin(client): ...
async def test_ws_sends_board_on_connect(client): ...             # Review Focus 5
async def test_ws_broadcast_on_change_only(client, fake_collect): ...
async def test_poll_loop_survives_collect_error(client, raising_collect): ...
async def test_bearer_works_without_origin(client): ...
async def test_api_board_has_no_text_fields(client): ...
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `uv run --project $B pytest $B/tests/test_auth.py $B/tests/test_server.py -v`

Expected: FAIL.

- [ ] **Step 3: Write `auth.py`, `server.py` and `__main__.py`**

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `uv run --project $B pytest $B/tests/test_auth.py $B/tests/test_server.py -v`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add skills/tmux-orchestrator/board
git commit -m "feat(board): localhost server with token cookie, Host and Origin checks, live board push"
```

---

### Task 10: Live terminal, open, and resume

**Files:**
- Create: `$B/src/board/term.py`, `$B/src/board/resume.py`
- Modify: `$B/src/board/server.py`: WebSocket binary frames, `open`, `resize`, `resume`, `/api/open` and
  `/api/resume`.
- Test: `$B/tests/test_term.py`, `$B/tests/test_resume.py`, plus additions to `$B/tests/test_server.py`

**Interfaces:**
- Produces (`term.py`):
  - `class TmuxClient`, with these methods:
    - `async start(session: str, cols: int, rows: int)`. It opens a pty with `os.openpty()`, sets its size, and runs
      `tmux attach -t =<session>` with `TERM=xterm-256color` and with `TMUX` and `TMUX_PANE` removed from the
      environment.
    - `tty: str`, from `os.ttyname(slave)`.
    - `async read() -> bytes`, which returns `b""` once the client exits.
    - `write(data: bytes)`.
    - `resize(cols: int, rows: int)`, through `TIOCSWINSZ`.
    - `async show(pane: str)`. It finds the pane's session with `tmux display -p -t <pane> '#{session_name}'`, then
      runs `tmux switch-client -c <tty> -t =<session>`, `select-window -t <pane>` and `select-pane -t <pane>`.
    - `async close()`, which detaches with `tmux detach-client -t <tty>`, then closes the fds.
  - Starting is lazy: the client starts on the first `open`. If it has exited, the next `open` restarts it.
- Produces (`resume.py`):
  - `resume_orchestrator(session_id: str, title: str, cwd: str, claude_cmd: str, root_pane: str | None) -> str`. It
    returns the tmux session name that was opened.
    - If the tmux session exists and its root pane is `dead` or `shell`, it runs `tmux respawn-pane -k -t <pane> -c
      <cwd> "<claude_cmd> --resume <id> -n <title>; exec ${SHELL:-/bin/zsh} -l"`.
    - If the session is gone, it runs `tmux new-session -d -s <tmux_safe_name(title)> -c <cwd>` with the same
      command.
    - If a session with that name exists and its root runs Claude, it raises `ResumeConflict`, and nothing runs.
- Server:
  - **`open`** accepts only a `pane` that is in the current snapshot with `openable=True`. Otherwise it sends
    `{"type": "error", "message": "not openable"}`. On success it marks the row seen.
  - **`resume`** accepts only a `session_id` that is the current snapshot's dead-root `session_id` or an
    orchestrator-role `ended` entry. On success it sends `focus` for the new root pane.
  - **`/api/open`** (Bearer only, used by `board.sh open`) broadcasts `focus` for the session's root pane.
    - If the session isn't in the snapshot yet, it first runs a fresh `collect`. A session still unknown after that
      returns 404.
    - With no page connected, it keeps the request as `pending_focus` and sends it to the next page that connects.

- [ ] **Step 1: Write the failing tests** (on a private tmux server through `TMUX_TMPDIR`)

```python
async def test_attach_and_type_reaches_pane(isolated_tmux):     # pane runs `cat`; write b"hi\r"; capture-pane shows "hi"
async def test_show_switches_to_other_session_pane(isolated_tmux): ...
async def test_resize_changes_client_size(isolated_tmux): ...   # tmux list-clients -F '#{client_width}' == cols
async def test_two_clients_independent(isolated_tmux): ...      # Review Focus 5: close one, other still reads
async def test_close_detaches_without_killing_session(isolated_tmux): ...
async def test_no_grouped_sessions_created(isolated_tmux): assert session_names() == {"s1", "s2"}
def test_resume_in_place_respawns_dead_root(isolated_tmux): ...        # AGENT cmd stubbed with `echo`
def test_resume_new_session_when_gone(isolated_tmux): ...
def test_resume_conflict_when_root_running(isolated_tmux): ...
async def test_ws_open_rejects_unknown_pane(client): ...
async def test_ws_resume_rejects_unknown_session_id(client): ...
async def test_api_open_pending_focus_delivered_on_connect(client): ...
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `uv run --project $B pytest $B/tests/test_term.py $B/tests/test_resume.py $B/tests/test_server.py -v`

Expected: FAIL.

- [ ] **Step 3: Write `term.py` and `resume.py`, and wire the server**

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `uv run --project $B pytest $B/tests -v`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add skills/tmux-orchestrator/board
git commit -m "feat(board): live tmux terminal per window, open and resume"
```

---

### Task 11: The page

**Files:**
- Create: `$B/static/{index.html,app.js,style.css,sw.js,offline.html,manifest.webmanifest,icon-192.png,icon-512.png}`
- Create: `$B/static/vendor/xterm/{xterm.js,xterm.css,addon-fit.js,LICENSE-xterm,VERSIONS}`. Use
  `npm pack @xterm/xterm @xterm/addon-fit` in the scratchpad and copy the built files flat. `VERSIONS` records both
  versions.
- Test: `$B/tests/test_server.py`. Check that `/` serves `index.html` and references only `/static/` paths, and that
  every file it references exists.

**Page behaviour (pinned):**
- **Layout:**
  - A sidebar on the left with the groups in order. Each row shows a state dot, `name`, the basename of `cwd`,
    `since`, a word chip, and a profile chip for any profile other than `claude`.
  - Under the groups, an **Ended today** section. Each row shows its title, profile, ended time and command, with a
    Copy button, and a **Resume** button for orchestrators.
  - The terminal takes the rest of the window.
- **Colours:** red for needs you, green for your turn, yellow for working, dim green for waiting on orchestrator, grey
  for ended. Unseen your-turn rows are bold.
- **Collapsing:** a ⟨ button collapses the sidebar to a 40 px strip of state dots. The terminal refits on every
  layout change and sends `resize`.
- **Opening a row:** clicking a row sends `open`. Outside rows show "Runs outside tmux: open its own terminal tab."
  A `focus` message opens that pane.
- **Ctrl+Alt+J** opens the first needs-you or unseen your-turn row, through
  `term.attachCustomKeyEventHandler` (return false). A **Next waiting** button does the same.
- **Badge:** the title is `(<badge>) Conversation board`, and `navigator.setAppBadge(badge)` runs when it exists.
- **Reconnecting:** the WebSocket reconnects with backoff of 1, 2, 4, then 8 seconds, then every 8 seconds. After a
  reconnect, it sends `open` again for the last pane.
- **Offline:** `sw.js` caches `offline.html`, and serves it when a navigation fetch fails. `offline.html` shows "The
  board isn't running" and the command
  `bash ~/.claude/skills/tmux-orchestrator/board/board.sh open`.
- **Manifest:** `name` and `short_name` are "Conversation board", `display: standalone` and `start_url: /`.

- [ ] **Step 1: Write the failing test for static references**

```python
async def test_index_references_exist(authed_client): ...   # parse src/href; each GET returns 200
async def test_manifest_public(client): assert (await client.get("/manifest.webmanifest")).status == 200
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `uv run --project $B pytest $B/tests/test_server.py -k "index or manifest" -v`

Expected: FAIL.

- [ ] **Step 3: Build the page and vendor xterm**

- [ ] **Step 4: Run the tests and confirm they pass, then check the page by hand**
  1. Run: `uv run --project $B pytest $B/tests -v`

     Expected: PASS.

  2. Run the server from the worktree on port `18491`, and open
     `http://127.0.0.1:18491/login?t=$(cat ~/.claude/board/token)` in a Chrome `--app` window.
  3. Check:
     - the tree matches Task 8 Step 5;
     - clicking an agent row shows its orchestrator's window with that pane active;
     - typing reaches it;
     - collapsing the sidebar refits;
     - Ctrl+Alt+J opens the top waiting row.

- [ ] **Step 5: Commit**

```bash
git add skills/tmux-orchestrator/board/static skills/tmux-orchestrator/board/tests
git commit -m "feat(board): sidebar, live terminal page, installable app shell"
```

---

### Task 12: `board.sh` launcher and LaunchAgent commands

**Files:**
- Create: `$B/board.sh` (bash 3.2, `set -euo pipefail`)
- Test: `$B/tests/test_board_sh.py`. It uses `BOARD_PORT=18492` and `BOARD_STATE_DIR=<tmp>`, and `BOARD_NO_WINDOW=1`
  so no Chrome opens.

**Interfaces:**
- Produces: `board.sh <command>`. `DIR="$(cd "$(dirname "$0")" && pwd)"` (logical, which keeps the
  `~/.claude/skills` path), `PORT=${BOARD_PORT:-18490}`, `STATE=${BOARD_STATE_DIR:-$HOME/.claude/board}`.

  | Command | Does |
  |---|---|
  | `ping` | `curl -fsS --max-time 1 http://127.0.0.1:$PORT/healthz`. Exit 0 if it says `ok` |
  | `start` | If ping fails: `nohup uv run --project "$DIR" python -m board --port $PORT >>"$STATE/board.log" 2>&1 &`, write `$STATE/board.pid`, then wait up to 10 seconds for ping |
  | `stop` | If the LaunchAgent is loaded, say "managed by launchd: run board.sh uninstall" and exit 1. Otherwise kill the pid in `board.pid` |
  | `status` | `running (launchd)`, `running (pid N)` or `stopped` |
  | `open [session]` | `start` if needed. With a session, POST `/api/open` with Bearer `$(cat "$STATE/token")`. Unless `BOARD_NO_WINDOW=1`, open `"$HOME/Applications/Chrome Apps.localized/Conversation board.app"` if it exists, otherwise `open -na "Google Chrome" --args --app="http://127.0.0.1:$PORT/login?t=<token>"` |
  | `install` | `uv sync --project "$DIR"`. Write `~/Library/LaunchAgents/local.tmux-orchestrator.board.plist` (see below). `launchctl bootout gui/$(id -u)/local.tmux-orchestrator.board 2>/dev/null || true`, then `launchctl bootstrap gui/$(id -u) <plist>`, then wait for ping |
  | `uninstall` | `launchctl bootout gui/$(id -u) <plist>`, then `rm <plist>` |

  The plist:
  - `Label` is `local.tmux-orchestrator.board`.
  - `ProgramArguments` is `/opt/homebrew/bin/uv run --project <DIR> python -m board --port <PORT>`.
  - `RunAtLoad` and `KeepAlive` are true.
  - `WorkingDirectory` is `<DIR>`.
  - `EnvironmentVariables` sets `PATH=/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin` and `HOME`.
  - `StandardOutPath` and `StandardErrorPath` are `~/.claude/board/board.log`.

- [ ] **Step 1: Write the failing tests**

```python
def test_ping_fails_when_stopped(): assert run("ping").returncode != 0
def test_start_ping_stop(): ...              # start -> ping 0 -> status "running (pid" -> stop -> ping != 0
def test_open_session_posts_focus(isolated_tmux): ...  # private server with session s1; start; open s1 (BOARD_NO_WINDOW=1);
                                                    # a WebSocket connected afterwards gets {"type":"focus"} for s1's root pane
def test_install_writes_plist_dry(monkeypatch): ...   # BOARD_DRY_RUN=1 prints the plist and the launchctl lines, runs nothing
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `uv run --project $B pytest $B/tests/test_board_sh.py -v`

Expected: FAIL.

- [ ] **Step 3: Write `board.sh`.** `BOARD_DRY_RUN=1` makes `install` and `uninstall` print their writes and
  `launchctl` calls instead of running them.

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `uv run --project $B pytest $B/tests/test_board_sh.py -v`

Expected: PASS.

Run: `/bin/bash -n $B/board.sh`

Expected: exit 0.

- [ ] **Step 5: Commit**

```bash
git add skills/tmux-orchestrator/board/board.sh skills/tmux-orchestrator/board/tests/test_board_sh.py
git commit -m "feat(board): board.sh launcher with start, open, and LaunchAgent install"
```

---

### Task 13: `tmux-claude` opens new orchestrators in the board

**Files:**
- Modify: `skills/tmux-orchestrator/scripts/tmux-claude.sh`
- Test: `$B/tests/test_tmux_claude.py`

**Interfaces:**
- Consumes: `board.sh ping` and `board.sh open <session>` (Task 12).
- Produces: `tmux-claude [--attach] <session> [repo] [prompt]`. `--attach` is only recognised as the first argument.
  `BOARD_SH="${TMUX_CLAUDE_BOARD:-$HOME/.claude/skills/tmux-orchestrator/board/board.sh}"`.
  - After the session exists (new or existing), unless `--attach`: if `bash "$BOARD_SH" ping` succeeds, run
    `bash "$BOARD_SH" open "$session"`, print `tmux-claude: opened '<session>' in the board`, and return 0.
  - Otherwise attach or switch-client as today.
  - The usage line names `--attach`.

- [ ] **Step 1: Write the failing tests** (zsh and bash, private tmux, `TMUX_CLAUDE_CMD=true`, a stub `board.sh`
  that logs its calls)

```python
@pytest.mark.parametrize("shell", ["bash", "zsh"])
def test_board_running_opens_in_board(shell, isolated_tmux, stub_board_up): ...   # stub log has "open s1"; no attach attempted
def test_board_down_attaches(shell, isolated_tmux, stub_board_down): ...          # falls through to tmux attach (stubbed)
def test_attach_flag_skips_board(shell, isolated_tmux, stub_board_up): ...
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `uv run --project $B pytest $B/tests/test_tmux_claude.py -v`

Expected: FAIL.

- [ ] **Step 3: Change `tmux-claude.sh`**

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `uv run --project $B pytest $B/tests/test_tmux_claude.py -v`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add skills/tmux-orchestrator/scripts/tmux-claude.sh skills/tmux-orchestrator/board/tests/test_tmux_claude.py
git commit -m "feat(tmux-orchestrator): tmux-claude opens new sessions in the board when it runs"
```

---

### Task 14: Docs

**Files:**
- Modify: `skills/tmux-orchestrator/README.md`. Add a section, **The board**:
  - what it shows;
  - the first run, as copy-ready blocks: `bash ~/.claude/skills/tmux-orchestrator/board/board.sh open`,
    then Chrome's window menu, Install;
  - starting at login (`board.sh install`, `uninstall`);
  - the security model in three lines;
  - extra profiles in `~/.claude/board/profiles.json`, with a made-up example;
  - the limits: elicitation dialogs, outside-tmux rows, window size shared with Ghostty.
- Add `board/` and `scripts/pane-state.sh` to the file table.
- Modify: `skills/tmux-orchestrator/SKILL.md`:
  - The state table gains `question`: "A question form (AskUserQuestion). Tell the user; never answer it".
  - The cheat sheet gains "Open the board: `bash ~/.claude/skills/tmux-orchestrator/board/board.sh open`".

- [ ] **Step 1: Write the docs**

- [ ] **Step 2: Check that every path in them exists**

Run: `grep -o '~/.claude/skills/tmux-orchestrator/[^ )`"]*' skills/tmux-orchestrator/README.md | sed 's#~/.claude/skills/tmux-orchestrator/#skills/tmux-orchestrator/#' | xargs ls`

Expected: no "No such file".

- [ ] **Step 3: Commit**

```bash
git add skills/tmux-orchestrator/README.md skills/tmux-orchestrator/SKILL.md
git commit -m "docs(tmux-orchestrator): how to open and install the conversation board"
```

---

### Task 15: Live trial against the real sessions

Nothing is committed in this task. Write the results in the PR body.

- [ ] **Step 1: Run the board from the worktree on port 18491**

```bash
BOARD_PORT=18491 bash ~/git/claude-agents/.claude/worktrees/conversation-board/skills/tmux-orchestrator/board/board.sh open
```

- [ ] **Step 2: Walk the spec's live checks one at a time, writing pass or fail with what you saw**
  1. Every running orchestrator and agent appears.
  2. A new orchestrator appears and opens in the board. Run:

     ```bash
     mkdir -p /tmp/board-trial && zsh -c 'source ~/git/claude-agents/.claude/worktrees/conversation-board/skills/tmux-orchestrator/scripts/tmux-claude.sh; BOARD_PORT=18491 TMUX_CLAUDE_BOARD=~/git/claude-agents/.claude/worktrees/conversation-board/skills/tmux-orchestrator/board/board.sh tmux-claude board-trial /tmp/board-trial'
     ```

     Afterwards, kill only `board-trial`. It's a session you made.
  3. Clicking a row and typing reaches that pane.
  4. A prompt only Ari may answer sorts first. `board-trial` opens on the folder trust dialog, because the folder is
     new, so it shows as needs you at the top.
  5. Closing the window leaves everything running.
  6. `tmux-claude` with the board stopped attaches as before.
- [ ] **Step 3: Check the existing hooks**
  - Pane borders and the status-bar dots still change.
  - A dial ring still shows (`harness device notify --list`).
  - `~/.claude/claude-console` still logs activity.
  - gstack's timeline hook still writes.
  - `agents.sh status`, `doctor` and `send` work in a session the board is attached to.
- [ ] **Step 4: Stop the trial server**

```bash
BOARD_PORT=18491 bash ~/git/claude-agents/.claude/worktrees/conversation-board/skills/tmux-orchestrator/board/board.sh stop
```

---

### Task 16: PR, then the LaunchAgent (Ari's yes, twice)

- [ ] **Step 1: Run the full test suite**

Run: `uv run --project skills/tmux-orchestrator/board pytest skills/tmux-orchestrator/board/tests -v`

Expected: PASS.

- [ ] **Step 2: Push and open the PR (Ari's yes)**

Show Ari the commit list and the diff stat. On his yes, push `feat/conversation-board` and open the PR against
`feat/tmux-orchestrator-names`, or against `main` once that PR has merged. The body is written with work-voice and
includes Task 15's results.

- [ ] **Step 3: Bring the main checkout up to date (Ari's yes)**

The main checkout still holds:
- Task 1's changes, uncommitted;
- the untracked `handover-template.md`;
- the untracked spec and plan.

`git pull` would refuse to overwrite them.
1. After both PRs merge, show Ari `git -C ~/git/claude-agents diff --stat -- skills/tmux-orchestrator`.
2. On his yes:
   - restore those four files with `git checkout --`;
   - remove the untracked `skills/tmux-orchestrator/handover-template.md`,
     `docs/superpowers/specs/2026-12-11-conversation-board-design.md` and
     `docs/superpowers/plans/2026-12-11-conversation-board.md`;
   - pull `main`.

Leave the unrelated staged files alone.

- [ ] **Step 4: Install the LaunchAgent (Ari's yes)**

Once the main checkout has the merged code, give Ari this command, or run it on his yes:

```bash
bash ~/.claude/skills/tmux-orchestrator/board/board.sh install && bash ~/.claude/skills/tmux-orchestrator/board/board.sh open
```

Then Ari uses Chrome's window menu, Install. Check after his next logout and login that the Dock icon opens a working
board.
