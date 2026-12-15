# Conversation board: design

Date: 2026-12-11. Status: draft for Ari's review. Source: `docs/plans/conversation-board-handover.md` and the
brainstorming session of 2026-12-11.

## Intent

Ari runs several Claude Code orchestrators at once, each in its own tmux session started with `tmux-claude`, and most
of them spawn agents as panes with `agents.sh`. Today, finding the one that waits on him means cycling through Ghostty
windows, tmux sessions and panes. Ghostty can hold a layout of splits and tabs, but it is hard to configure, and every
new orchestrator has to be added to it by hand.

He wants **one app window** that:

- lists every orchestrator and the agents under it, live, with what each is doing;
- picks up a new orchestrator or agent by itself, with nothing to configure or register;
- lets him answer any of them from that same window, in the agent's real terminal.

Success: Ari keeps one window open, sees who needs him at the top, clicks it, answers, and moves on. He no longer
switches Ghostty windows or tmux sessions to find or answer an agent.

## Goals (first version)

1. A sidebar listing every live Claude conversation on this Mac, in every configured profile (`~/.claude`, plus any listed in
   `~/.claude/board/profiles.json`), grouped as a tree: orchestrator, then its agents.
2. Each row shows: name, folder, state, since when, and the last checkpoint status word (`DONE`, `NEEDS_YES`,
   `NEEDS_CONTEXT`, `BLOCKED`, `WAITING`) when there is one.
3. Rows that wait on Ari sort first (see "States and order").
4. Clicking a row shows that conversation's live terminal in the main area, with its pane selected. Ari types into it
   as in Ghostty: free text, permission menus, question forms.
5. New orchestrators and agents appear within a few seconds of starting, and closed ones leave the live list, with no
   setup.
6. A section for conversations that ended today, each with its exact resume command and a Resume button.
7. A count of rows that wait on Ari in the window title and, when the app is installed, on its Dock icon.

## Non-goals (first version)

- **Harness.** Parked by Ari on 2026-12-11. No dial cards on the board, no Harness API, no change to Harness.
- **In-process subagents** (the Agent tool). Seeing them needs the SubagentStart and SubagentStop hooks, which means a
  settings change.
- **The orchestrator's "next step"** from its plan's Status table.
- **Other machines.** This Mac only.
- **macOS notifications.** They can come later.
- **Answering conversations that run outside tmux** (two today, in plain terminal tabs). They are listed, marked
  "outside tmux", and cannot be opened in the app. Since 2026-12-13 a click brings their own terminal forward
  (see "Conversations outside tmux" below).
- **Starting new orchestrators or agents from the app.** `tmux-claude` and `agents.sh` stay the way to start them.

## Anti-goals

The board fails, even if it works, if it:

- shows message text anywhere outside the terminal view. Transcripts can hold client data. The sidebar shows names,
  folders, states, times and status words only.
- slows down, prints from, or changes any Claude Code hook, or breaks the hooks already installed: the
  `agent-state-hook.sh` pane borders, the Harness hooks and dial, the claude-console activity hook, gstack's
  `timeline-stop-hook`, the voice capture hook and the `afplay` sounds.
- breaks `agents.sh` or `tmux-claude` for the orchestrators, for example by creating tmux sessions they mistake for
  their own.
- lets anything but Ari's own browser on this Mac reach a terminal.
- disagrees with `agents.sh status` about an agent's state, because two copies of the state rules drifted apart.
- needs Ari to edit any config when he starts a new orchestrator.

## Constraints

- macOS, tmux 3.2 or newer (installed: 3.8). Shell scripts run on `/bin/bash` 3.2.
- No change to any profile's `settings.json` without Ari's yes. The first version needs
  none.
- Never read `~/.harness/auth`, `~/.harness/connections/harness-key.json`, `~/.config/gh/`, `~/.aws/` or `~/.azure/`.
- Code lives in `~/git/claude-agents` (github.com/arigsela/claude-agents, a **public** repo). Commits, pushes and PRs only
  at Ari's yes, from a branch.
- Every command given to Ari is a copy-ready block with full absolute paths.
- **The repo is public.** Committed files carry no client names, real session names or conversation titles, account
  emails, or `/Users/<name>` paths.
  - Extra profiles, such as a client's, live in a local, uncommitted `~/.claude/board/profiles.json`: a JSON list of
    `{"name", "home", "claude_cmd"}`.
  - Every commit is checked first against local leak patterns, which are never committed either.
  - Examples and tests use made-up names.

## Approaches considered

| | Approach | Trade-offs |
|---|---|---|
| A | Native Mac app: Swift, SwiftUI and the SwiftTerm terminal view | Real Dock app, menu-bar badge, native notifications. Most code; this Mac has only the Command Line Tools, not Xcode, so bundling and signing are by hand; SwiftTerm renders a step below Ghostty; every change is a Swift rebuild |
| **B** | **Local web app in its own window: a small server on `127.0.0.1` and a page using xterm.js** | Fastest to build and to change; xterm.js is VS Code's terminal, where Claude Code renders well; Chrome installs it as an app with its own Dock icon. A terminal served to a browser must be locked to this Mac's user; one more background process |
| C | No new app: a tmux popup listing everything, plus a status line across sessions, in one Ghostty window | Cheapest and keeps Ghostty's terminal. The list is a popup, not a sidebar beside the terminal; no Dock badge; not the app Ari asked for |

Earlier options that were dropped: building the board inside Harness (its app shows only agents Harness started, and
moving the orchestrators under Harness was parked), and Ghostty automation (the pain is Ghostty's configuration).

**Ari picked B** on 2026-12-11. If a native app is wanted later, it can wrap the same server.

## Decided with Ari

- The board is an app window, not a tmux popup, and not inside Harness.
- Answering happens in the agent's live terminal inside the app (option 1 of the answer-style question), not in a
  reply box.
- Discovery is automatic: no list of orchestrators to maintain.
- Approach B: a local web app in its own window.
- The board replaces Ghostty for agent work. Ghostty stays for everything else, so the board is normally the only
  tmux client attached to orchestrator sessions.
- The board's server starts at login through a LaunchAgent, so the Dock icon always works.

## Design

### Parts

1. **Server**: Python 3 with `aiohttp` (HTTP and WebSocket in one library), run with `uv`. It binds `127.0.0.1` only.
   - It discovers conversations and computes their state every 2 seconds.
   - It pushes changes to the page over a WebSocket.
   - It runs one tmux client in a pseudo-terminal for each open app window, and streams that client to the page's
     terminal.
2. **Page**: plain HTML, CSS and JavaScript with xterm.js and its fit addon, vendored with their licenses (no CDN, no
   build step).
   - A sidebar holds the tree.
   - The main area holds the terminal.
   - A web app manifest and a minimal service worker let Chrome install it as an app.
3. **Launcher**: `board.sh`. It starts the server if it isn't running, waits until the server answers, then opens the
   app window: the installed app if there is one, otherwise a Chrome `--app=` window, which has no tabs or address bar.

**Where to build.** The skill folder is live: `~/.claude/skills/tmux-orchestrator` is a symlink to the main checkout,
so running orchestrators use whatever is there.
1. The uncommitted tmux-orchestrator changes on `main` go out first as their own PR, at Ari's yes. They are the `-n`
   session names, the status-word default prompt and `handover-template.md`, and the board depends on the first two.
2. The board is then built on a branch from that, in a git worktree. Running orchestrators see its `agents.sh`
   changes (the `Orchestrator:` prefix and the shared state rule) only when it merges.
3. Until then, live testing runs the board from the worktree's path.

Code lives in `skills/tmux-orchestrator/board/`, next to `agents.sh`. The skill folder is symlinked into
`~/.claude/skills/`, so the launcher has a fixed path:
`~/.claude/skills/tmux-orchestrator/board/board.sh`. The uv environment (`.venv`) is gitignored.

### Discovery

Sources, all read locally:

| Source | Gives |
|---|---|
| `~/.claude/sessions/<pid>.json`, and `<home>/sessions/<pid>.json` for each extra profile | Every running Claude: `pid`, `sessionId`, `cwd`, `name`, `status` (`busy`, `idle`, `shell` seen), `kind`, `tmux` (`"<session>:@<window>.%<pane>"`, absent outside tmux), `procStart`, `updatedAt`. The folder gives the profile |
| `tmux list-panes -a -F …` | Every pane: session, window, pane id, `@agent`, `@state`, `@from`, `@since`, `pane_title`, `pane_dead`, current command, path |
| The conversation's transcript, `~/.claude*/projects/*/<sessionId>.jsonl` | The last checkpoint status word only, and for ended conversations the title (`custom-title` records) and folder |

Rules:

- **A session file is live only if** its `pid` runs and that process's start time matches `procStart`. Stale files
  stay behind, and process ids are reused: on 2026-12-11, `1121.json` from Dec 10 pointed at pane `%127`, which no
  longer existed, while some other process had pid 1121.
- **An orchestrator is a tmux session.** Its root row is the pane whose `@agent` is `orchestrator`. When no pane has it
  (an orchestrator that never ran `agents.sh init`), the root is the session's first pane running Claude. Every other
  pane running Claude in that session is an agent under it.
- **A tmux session with no Claude pane** (a session that dropped to its shell) shows as an orchestrator row in state
  `ended`, until the session is gone.
- **Conversations outside tmux** sit in their own group, "outside tmux", and their rows cannot be opened in the
  app. A click brings the conversation's own app forward (Ari, 2026-12-13): in Ghostty the exact tab, matched by the
  Claude process's tty through Ghostty's AppleScript; in VS Code the window that has the conversation's folder open,
  from VS Code's `storage.json`; any other app found among the process's parents comes forward as it is.
- **Names:** the session file's `name` (set by `-n`: `orch-a`, `orch-a-agent1`). The agent row shows
  `@agent` (`agent1`) when it is set.
- **The board's own conversation is listed like any other.** It isn't special.

### States and order

The board's states, in sort order:

1. **Needs you**: a prompt only Ari may answer, in any pane. That is:
   - a permission prompt (`@state` = `needs-you`, or the screen matches `agents.sh`'s permission patterns);
   - a folder trust dialog;
   - a question form (AskUserQuestion);
   - an elicitation dialog.
2. **Your turn**: a conversation whose turn ended and whose last prompt came from Ari (`@from` = `you`), or an
   orchestrator root whose turn ended. That an idle orchestrator waits on Ari is a call made in this design (see
   below): either it asks him something or it reports.
3. **Working**.
4. **Waiting on orchestrator**: an agent whose turn ended after a prompt from its orchestrator (`@from` =
   `orchestrator`). The orchestrator handles it, so it doesn't count toward Ari's badge.
5. **Ended**: Claude exited, and the pane is dead or at a shell.

**The status word splits "Your turn"** (Ari, 2026-12-13). Orchestrators start every reply that ends a turn with a
status word (`SKILL.md`, "Ending a turn"). A "Your turn" row whose last reply starts with one becomes:
- **Asks you** (`NEEDS_YES`, `NEEDS_CONTEXT`, `BLOCKED`): orange, sorts right after "Needs you", and always counts in
  the badge;
- **Done** (`DONE`): blue with a check, sorts right after "Your turn", and counts until opened;
- **Waiting on agents** (`WAITING`): dim green, sorts right after "Working", and never counts.
A row with no word stays "Your turn". A prompt, a spinner or an agent waiting on its orchestrator wins over the word.

Within a state, the oldest `since` comes first. A tree keeps orchestrators together: an orchestrator sorts by the
most urgent state among itself and its agents, and its agents sort inside it.

**The badge** and the title count every "Needs you" row, and every "Your turn" row Ari has not opened since it
entered that state. Opening a row marks it seen until its state changes. Without this, an orchestrator that ended its
turn with a background `agents.sh watch` running would count all day.

**`@from` must mean that Ari typed the prompt.** It does not today:
- `agents.sh spawn` passes the agent's first prompt ("Read HANDOVER.md…") as a command-line argument, without the
  `Orchestrator:` prefix that `send` adds;
- so `agent-state-hook.sh` records `@from=you` for every newly spawned agent (seen live on 2026-12-11 on a spawned
  agent: `done`, from `you`).

Fix: `agents.sh` starts the default spawn prompt, and any `--prompt`, with `Orchestrator: `, the way `send` does.
The hook needs no change.

**Claude's own `status` beats a stale hook state.** A turn can start without a UserPromptSubmit hook, for example one
woken by a background task or a message. The hook state then still says `done` while the agent works. When the
session file says `busy`, the state is working. This goes into the shared state rule, so `agents.sh status` gains it
too.

**The state rules must have one definition.** `agents.sh`'s `pane_state` already decides `dead`, `shell`, `trust`,
`permission`, `working` and `idle` from hook state plus the screen. The board must not keep a second copy that
drifts:
- either move `pane_state` into a script that both `agents.sh` and the board call;
- or have the board call it.

The board adds only the "your turn" and "waiting on orchestrator" split, from `@from`.

**Status word:** the first word of the conversation's last checkpoint, if it is one of `DONE`, `NEEDS_YES`,
`NEEDS_CONTEXT` or `BLOCKED`. Agents send checkpoints by SendMessage, or print them when SendMessage fails, so the
word is in either:
- the last assistant text, or
- the last SendMessage tool call's message.

Read only those records, only when the transcript's modification time changed, and keep only the word.

### Terminal

- **One tmux client per app window,** started in a pseudo-terminal by the server as `tmux attach -t =<session>`.
- **Clicking a row moves that same client** with `tmux switch-client -c <client tty> -t <target>`, then
  `select-window` and `select-pane` on the row's pane. The terminal is the session's real window: orchestrator and
  agents as laid out by `agents.sh layout`, with the clicked pane active.
- **Typing goes straight to tmux.** The tmux prefix, zoom and copy mode work as in Ghostty.
- **Selecting a pane changes that window's active pane for every client,** Ghostty's included. tmux has one active
  pane per window. This is accepted.
- **Window size follows the client used last** (tmux's default `window-size latest`). The board is normally the only
  client, so its terminal sets the size.
  - The sidebar collapses, and the terminal takes the rest of the window, so `agents.sh spawn` keeps room for its
    split panes.
  - If Ghostty is attached to the same session as well, its view resizes and jumps with the board's clicks. Ari
    accepted that on 2026-12-11.
- **Starting an orchestrator lands it in the board.** Today `tmux-claude` attaches the terminal it was run from, which
  would pull agent work back into Ghostty.
  - When the board's server answers, `tmux-claude` creates the session detached and asks the board to open it. The
    board's window comes forward with that session selected, and `tmux-claude` prints one line saying so.
  - When the board isn't running, `tmux-claude` attaches as today.
  - `tmux-claude --attach` forces today's behaviour.
- **No grouped sessions** (`new-session -t`). They would appear in `tmux list-sessions`, and `tmux display -p -t
  %<pane> '#{session_name}'` may then name the grouped session. `agents.sh` derives its session from that, so its
  `@orch_name` would be missing. Use one only if a test shows `agents.sh` and `tmux-claude` are unaffected.
- **When the page closes,** its tmux client detaches. The conversations keep running.

### Ended today

Conversations whose transcript changed since local midnight and that are not live, in both profiles:
- **Title:** from the last `custom-title` record, or the folder name.
- **Folder** and **profile**.
- **Ended at:** the file's modification time.
- **Exclude** headless `claude -p` runs: some skills start many, and they would flood the list. Which
  transcript field marks them is to be checked.

**Resume command**, shown copy-ready:

```bash
TMUX_CLAUDE_CMD="claude --resume <sessionId>" tmux-claude <title> <folder>
```

For another profile, `claude` becomes that profile's `claude_cmd` from `profiles.json`. It must be a full path,
because a shell alias isn't visible inside tmux.

**Each conversation appears once.** A conversation whose pane still exists stays in the live tree as "Ended", for
example a dead agent pane kept by `remain-on-exit`, or an orchestrator pane at its shell. Only conversations with no
pane left are listed under "Ended today".

**Resume button: orchestrators only.** Agents belong to their orchestrator. A standalone session would show up as a
new orchestrator, and `agents.sh send` from the real orchestrator couldn't find it.

- **The orchestrator's tmux session still exists** and its root pane sits at a shell: the board resumes in place. It
  runs `tmux respawn-pane -k -t <pane> -c <folder> "<claude> --resume <sessionId> -n <title>; exec ${SHELL:-/bin/zsh}
  -l"` on that pane, so agents under it keep their places.
- **The session is gone:** the board runs `tmux new-session -d -s <title> -c <folder>` with the same command.
- **Afterwards,** the board opens it.

A click starts a conversation, so this only ever happens from Ari's click.

**Agents get a copy-ready command, no button:**
- a dead pane: `ORCH_PANE=%<orchestrator pane> bash ~/.claude/skills/tmux-orchestrator/scripts/agents.sh
  restart <name>`;
- no pane left: `cd <folder> && <claude> --resume <sessionId>`.

### Security

A browser terminal is a shell for anyone who can reach it.

- **Network:** the server listens on `127.0.0.1` only, on a fixed port with an override.
  The page is at `http://board.localhost:18490`, the server bound to loopback (Ari's decision 2026-12-11): both
  `127.0.0.1` and `::1`, and it refuses to start if either is taken.
- **Token:**
  - On its first start, the server makes a random token and saves it `0600` in `~/.claude/board/token`. Later starts
    reuse it, so a cookie keeps working across server restarts. Deleting the file rotates it.
  - The launcher opens the page with the token once. The server then sets an `HttpOnly`, `SameSite=Strict` cookie
    that lasts 30 days, and redirects to a URL without the token.
- **Requests:** every HTTP request and WebSocket upgrade needs the cookie, and a WebSocket upgrade's `Origin` must be
  the server's own. There is no CORS.
- **What the page can send:** only pane ids (`^%\d+$`), session names, and session ids taken from the server's current
  lists, plus terminal input and resize events. It never sends a command line, a path or a tmux command.
- **No outside requests:** the page makes none, and xterm.js is vendored. Since 2026-12-14 the server's only
  outside calls are `gh pr view`, for the PR labels (see "Top bar, PR labels and manual order").

### Privacy

- The sidebar never shows message text (see Anti-goals).
- The terminal shows the live screen, the same as Ghostty.
- The server logs states and errors, never screen content or transcript text.

### Launch and install

- **First run:**
  1. Ari runs `~/.claude/skills/tmux-orchestrator/board/board.sh`.
  2. It opens a Chrome app window.
  3. Chrome's "Install" in the window menu adds a Dock icon. That is a one-time click, and the launcher opens the
     installed app from then on.
- **Starting at login** (Ari's choice, 2026-12-11).
  - `board.sh install` writes `~/Library/LaunchAgents/local.tmux-orchestrator.board.plist` and loads it with
    `launchctl bootstrap gui/$(id -u)`. The agent has `RunAtLoad` and `KeepAlive`.
  - `board.sh uninstall` undoes both.
  - The plist sets `PATH` to include `/opt/homebrew/bin`, where `tmux` and `uv` live, because launchd starts with a
    minimal environment.
  - The tmux socket is `/private/tmp/tmux-501/default`. Check that a launchd-started server reaches it.
  - The server logs to `~/.claude/board/board.log`.
- **Without the LaunchAgent** (before install, or after uninstall), `board.sh` starts the server in the background,
  with a pid file in `~/.claude/board/`, and `board.sh stop` stops it.
- **The server isn't running:** the service worker shows a page saying "The board isn't running", with the
  copy-ready command to start it.

## Calls made in this design (not Ari's decisions; correct any)

1. Python with `aiohttp` and `uv` for the server, plain JavaScript with vendored xterm.js for the page. The repo is
   mostly Python, and `uv` is already how its projects run.
2. Code under `skills/tmux-orchestrator/board/`, launched by a fixed path. Nothing is installed in `~/.local/bin`.
3. The state split into Needs you, Your turn, Working, Waiting on orchestrator and Ended, and that an idle orchestrator
   counts as waiting on Ari until he opens it.
8. `agents.sh` prefixes spawn prompts with `Orchestrator: `, and the shared state rule trusts Claude's session-file
   `busy` over a stale hook `done`. Both also change what `agents.sh status` reports.
9. The Resume button is for orchestrators only, and resumes in place when their tmux session still exists. Agents get
   a copy-ready command.
10. The pending tmux-orchestrator changes on `main` ship first as their own PR, and the board is built in a worktree.
11. When the board runs, `tmux-claude` opens new orchestrators in the board instead of attaching the terminal it was
    run from. `--attach` keeps today's behaviour.
12. The token persists across server restarts, and the cookie lasts 30 days.
4. The terminal is the session's whole window, with the clicked pane active, not the one pane zoomed. Zoom is
   per-window in tmux and would change Ghostty's view too.
5. Ended conversations from today only, with a Resume button.
6. No hook or settings change in the first version.
7. The Dock badge and window title counts are in the first version; macOS notifications are not.

## Left to the builder

- Module layout, the WebSocket message format and the page's styling. Keep it calm and dense, with readable state
  colors matching the pane borders: yellow working, red needs you, green done, grey ended.
- How the shared state rules are factored between `agents.sh` and the board, within "one definition".
- The port number (avoid Harness's `18473`).
- How to tell headless runs from interactive ones in a transcript.
- What the session file's `status` value `shell` means, and whether `status` adds anything over the hook state.
- How Claude Code's question form (AskUserQuestion) and elicitation dialogs look on screen, to detect them.

## Testing

- **Unit tests (pytest):**
  - discovery from fixture session files and fake `tmux list-panes` output, including a stale file with a reused pid,
    a session with no Claude pane, an orchestrator without `@agent`, a conversation outside tmux, and both profiles;
  - state and order rules;
  - status-word extraction from fixture transcripts, and a check that no other text leaves the parser;
  - the security checks: missing cookie, wrong origin, a pane id not in the list.
- **Against the live sessions:**
  1. Every running orchestrator and agent appears.
  2. A new `tmux-claude` session and an `agents.sh spawn` appear without setup.
  3. Clicking a row and typing reaches that pane.
  4. A permission prompt sorts first.
  5. Closing the window leaves everything running.
  6. `tmux-claude` with the board running opens the new session in the board, and with the board stopped attaches as
     before.
  7. After `board.sh install` and a logout and login, the Dock icon opens a working board.
- **Existing hooks still work:** pane borders and the status-bar dots, the dial, the claude-console activity hook,
  gstack's timeline hook. `agents.sh status`, `doctor` and `send` work in a session the app is attached to.

## Done when

- The first version shows every live conversation in every configured profile as an orchestrator-and-agents tree, with state,
  since and status word, and sorts needs-you first.
- Clicking a row puts its live terminal in the app, and typing there answers the agent.
- New orchestrators appear without configuration.
- It was tried against the live sessions, and the existing hooks still work.
- `skills/tmux-orchestrator/README.md` says how to open the board.

## Top bar, PR labels and manual order (Ari, 2026-12-14)

Ari asked for all three and left the design to the builder. The calls:

- **Top bar.** Plan usage per profile (weekly, and 5-hour when reported), read from the JSON Claude Code pipes to its
  status line, which the claude-console handler saves under `/tmp/claude-console/sessions`. The board maps each file's
  `session_id` to a profile, keeps the last value per profile in `~/.claude/board/usage.json`, and drops a window once
  its reset time passes. Next to it: needs-you (red and orange), working, done and ready-PR counts. Cost is left out:
  Claude Code writes its `cost-state` record only now and then, so a total would undercount.
- **PR labels.** A conversation's PRs come from the `pr-link` records in its transcript, read incrementally. A slower
  loop asks `gh pr view` for their state, at most every 2 minutes per open PR and never again once closed or merged.
  A row shows open, non-draft PRs, coloured by their checks. Nothing else shows: not merged or closed PRs, and
  not a PR the active `gh` account cannot read (Ari, 2026-12-14: only active PRs).
  Clicking the label opens the PR.
- **Manual order.** Whole groups (an orchestrator with its agents, or the outside group) are dragged by their heading.
  The order is kept server-side in `~/.claude/board/order.json`. Groups not in it come first, in urgency order. Auto
  clears it. Rows inside a group keep sorting by state.

## Stable list order and a fuller usage bar (Ari, 2026-12-14)

- **Order.** Ari saw the list change order suddenly: rows sorted by state, so every state change moved them. The list
  now keeps its order: tmux sessions in the order they started (`#{session_created}`, oldest first, ties by name),
  agents in pane order, the outside group last, its rows by process id. A state change recolours the dot only; the
  badge, the colours and Next waiting carry urgency. A dragged order still wins; groups not in it now go to the
  bottom, so a new session never moves the others. The Auto button became Reset order.
- **Usage.** "Claude week 39%" was not enough. Each window now shows how much is left, a bar with a tick for how much
  of the window has passed, the reset day and time, and a countdown; it turns orange when usage runs ahead of the
  time passed. Ari asked how much Fable is left: Claude Code's status-line JSON documents only `five_hour`,
  `seven_day` and a gateway `spend_limit` (code.claude.com/docs/en/statusline, checked 2026-12-14), with no per-model
  window, so the bar says the figures cover all models.

## New: start an orchestrator from the board (Ari, 2026-12-14)

Ari asked whether the board could spin up new orchestrators, and said yes to a New button with four fields: name,
folder, profile and an optional first message.

- The page sends `new` over the WebSocket; the server validates every field again and runs what `tmux-claude` runs:
  `tmux new-session -d -s <name> -c <folder> -n claude "<claude> -n <name> [message]; exec $SHELL -l"`, then sets
  `@tmux_claude 1`. It shares the Resume lock, waits for the row to be openable, and sends `focus`.
- A name that is already an openable row is opened, as `tmux-claude` reattaches. A tmux session of that name the
  board does not list is refused.
- `new-form` returns the folders to offer (the board's conversations first, then `~/git`) and the profile names.
  Errors come back as `new-error` and show in the form, which stays open.
- A first message starting with `-` is refused instead of passed after `--`: nobody has checked that Claude's
  command line accepts `--`, and a wrong guess would break every start with a message.

## Shell panel (Ari, 2026-12-14)

Ari asked for a place in the app to run commands, and named AWS CLI commands, his own apply wrapper and OpenTofu.
That is a real shell, so the panel is a second terminal, not a command box. The calls:

- **Where.** A panel under the conversation terminal, so a command runs in view of the conversation that asked for
  it. Toggled by a Shell button in the top bar or Ctrl+`; its height is dragged and remembered.
- **What runs.** One tmux session, `board-shell`, of plain login shells, a tmux window per tab. tmux gives
  persistence for free: hiding the panel or restarting the server only detaches. The session has no Claude and no
  `@agent` pane, so the list leaves it out. Its status line is off; the panel draws the tabs.
- **Folders.** The first shell and each `+` tab start in the folder of the conversation the page has open (looked
  up on the server from the pane id), else the home folder. A tab is not tied to a conversation and does not
  follow the selection: a running `tofu apply` must not move out of view because another row was clicked.
- **Transport.** A second WebSocket, `/ws/shell`, with the same cookie and Origin rule as `/ws`: bytes both ways
  for a `tmux attach` client of its own, text for `start`, `resize`, `tab-new`, `tab-select`, and `tabs`,
  `shell-ended`, `shell-error` back. Hiding the panel closes the socket, so no hidden client holds the window size.
- **Not built.** Closing a tab from the page (type `exit`), renaming tabs, and a shell per conversation.

## Wheel scrolling and static caching (Ari, 2026-12-14)

- Ari could not scroll a conversation. xterm 6.0 scales a wheel step under 50px to 0.3 of its distance before it
  reports it to tmux, so a mouse-wheel notch on macOS (about 4px) and a slow trackpad swipe sent nothing: ten 4px
  steps produced no mouse report. The page now handles the wheel itself (`attachCustomWheelEventHandler`) and sends
  SGR wheel reports: at least one line a notch for a mouse, the distance moved for a trackpad. Chrome tells the two
  apart by `wheelDeltaY`, which is 3 x `deltaY` for a trackpad. Both terminals use it.
- Static files went out with no `Cache-Control`, so Chrome could reuse an old `app.js` after a reload. They now
  carry `no-cache`: the browser keeps its copy and asks before each use.
- **Select to copy** (Ari, 2026-12-14). A drag-selection vanished and nothing was copied: tmux copies by sending the
  terminal OSC 52, which xterm.js ignores by default. The page now handles OSC 52 for both terminals and writes the
  text to the clipboard. It honours only a set; a request to read the clipboard (`?`) is never answered.
- **No terminal reset on a switch** (Ari, 2026-12-14). After opening a second conversation, a drag selected text
  across both panes without copying it, and the wheel did not scroll. The page called `term.reset()` on every
  open, but the server moves the same tmux client with `switch-client`, and tmux sends the mouse, paste and
  screen modes only when a client attaches. The reset dropped them, so the page handled the mouse itself. The page
  now resets only when its socket opens, which is when a new tmux client attaches. This, more than the wheel
  scaling above, is the likely cause of the first scroll report.

## Document viewer (Ari, 2026-12-14)

Ari wanted to read the plans and reports a conversation names without leaving the board. He chose a separate
window over a panel in the board (it shrinks the terminal) and over handing the file to a Mac app (the formatting
then depends on that app).

- **Click.** Cmd+click in either terminal. The page keeps that click from the terminal and sends the cell
  (`doc-at`). The server finds the pane under it (`list-panes`), reads that pane's screen (`capture-pane`) and
  takes the word under the click. Programs wrap a long path themselves, so the word is also tried joined with up
  to three lines after it and before it; the first candidate that is a file the board may show wins. A relative
  path starts at the pane's folder.
- **Which files.** Under the home folder after links are followed; `.md`, `.markdown`, `.txt`, `.tsv`, `.csv`;
  at most 2 MB; no dot-folder except `.claude`, `.github` and `.superpowers`. A refusal never repeats the path.
- **Page.** `GET /doc?path=` on the page host with the cookie. The server renders it (markdown-it-py, raw HTML
  off, so a file's HTML shows as text). Images are not fetched; a link to another file goes back through `/doc`;
  a web link opens its own window. The page has its own Content-Security-Policy: the board's script and style,
  nothing else. `GET /api/doc/stat` gives a value that changes with the file, which the open window polls every
  2 s to load it again.
- **Not built:** syntax colours in code, a table of contents, editing.

## What is scheduled (Ari, 2026-12-14)

Ari saw a conversation waiting to run a check at a set time and wanted the top bar to say what is scheduled. He
chose to show each item's one-line label, not only its time and conversation.

- **Waiting commands.** Claude Code keeps no list. The board reads the processes once per poll (`ps`, reused for
  5 s): a `sleep` of 60 s or more under a conversation's own process means a command of its is waiting, due at
  the sleep's start plus its length. The label is the description of the background Bash call in the transcript
  whose command text is in that process's command line; without a match it reads "Background command".
- **Wake-ups and cron jobs** live only in the session's memory, so they come from the transcript
  (`ScheduleWakeup`, `CronCreate`, `CronDelete`) and count only when the record is newer than the running
  process: a resumed session has lost them. A cron job's next run is worked out from its five fields in local
  time, up to 8 days ahead; Claude Code's own small offset is not modelled, so that time is approximate.
- **Shown.** Each row carries `timers` (due, label, kind, repeats). The page adds a clock chip to the row and a
  top-bar button with the count and the next time, which opens the list.
- **Privacy.** Only scheduling tool calls are parsed; a label is at most 120 characters of one line. This is the
  first model-written text other than a status word that the board shows, by Ari's decision above.
- **Not covered:** cloud scheduled tasks, and anything that waits without `sleep`.

## Shell resize bar (Ari, 2026-12-14)

Ari asked for a way to change the shell's height. The grip was already there but was 5px, had no colour, and sat
mostly under the conversation above it (a negative margin put it behind a positioned element), so about 2px could
be grabbed. It is now a 9px bar with a handle mark that lights up on hover and while dragged. A double-click
returns the panel to its default height.

## Waiting on its agents, and Ended today (Ari, 2026-12-14)

- Ari could not tell an orchestrator that wants him from one that only waits for its worker: both were green
  unless the orchestrator wrote `WAITING`, and most do not. The board now works it out: an idle orchestrator with
  no status word and at least one working agent is `waiting-agents`. A status word still decides when there is
  one. If its last reply ends with a question mark it stays your turn, so a question is not hidden; the transcript
  reader returns that as a yes or no next to the status word, never the text.
- `waiting-agents` is drawn as a hollow grey ring with a note of how many agents are working, not dim green, which
  read too close to green. It does not count in the badge or Next waiting.
- Risk accepted: a question asked without a question mark, while an agent works, shows as waiting until the
  agent stops.
- Ended today lists orchestrators only. Ended agents are still matched to their dead panes for the row's resume
  command.

## Open PRs list (Ari, 2026-12-15)

Ari starts each day by asking one orchestrator which PRs are open, and wanted that as a constant list at the bottom
left. He chose the PRs the board's own conversations opened over every open PR of his on GitHub.

Approaches considered:

- The PRs the board's conversations opened, kept after the conversation ends. Chosen: it answers "which PRs does
  each agent have", and the links and the `gh` lookups were already there.
- Every open PR he authored, from a GitHub search, with the agent named where known. It also finds PRs opened by
  hand, but needs a search per account and `gh` has one active account. Not built; it can be added to the same
  list later.

What was built:

- `prlist.PrBook` records each PR a row shows (URL, repository, number, group key, row name and role) in
  `open-prs.json` in the state folder, and drops it when `gh` reads it as merged or closed. A row's own chip is
  unchanged and still goes when the row does.
- The first row to show a PR owns it, except that an agent takes it from an orchestrator or an outside row: an
  orchestrator's transcript can name its agent's PR.
- Drafts are listed and marked. The row chip still shows only PRs ready for review.
- A PR `gh` has not read yet, or cannot read, is kept and not listed; the ones it cannot read are counted under the
  list. Same rule as the row chip: a merged PR `gh` cannot see never shows as open.
- Review state comes from the same `gh pr view` call: GitHub's review decision, or, where the branch asks for no
  review and GitHub gives none, each reviewer's latest review. `--jq` keeps reviewer names and review text out of
  the board's process.
- The list holds at most 200 PRs; the oldest go first.
- The page groups the list by board group, in the sidebar's order, then groups no longer on the board. The panel
  sticks to the foot of the sidebar, takes at most 40% of its height, and folds (kept in `localStorage`).

My calls, not Ari's: drafts shown, the fold, the 40% height, the count of unreadable PRs, and no manual tick
boxes (the "checklist" is the state marks).

## PR links in another Chrome profile (Ari, 2026-12-15)

Ari's board runs in his personal Chrome profile, so every PR link opened there, and a client's PRs belong in the
client's profile. A page cannot choose the profile a link opens in, so the server does it.

Approaches considered:

- By the repository's owner, from `links.json` in the state folder. Chosen.
- By the conversation's Claude profile. Dropped: a conversation can work on a client's repository from the
  personal Claude profile, and Ari's do.
- Install the board in the other Chrome profile. Dropped: it only moves the problem to the personal PRs.

What was built:

- `links.py` reads `[{"owner", "chrome_profile"}]`. `chrome_profile` is a profile folder name or an account
  email, checked against a fixed pattern so it cannot carry another Chrome switch.
- The board's JSON lists the owners that have a rule (`link_owners`). For those, the row's PR chip and the Open
  PRs list send `{"type": "link", "url"}` and the server runs
  `open -na "Google Chrome" --args --profile-directory=<folder>` (or `--profile-email=<email>`) with the URL. Other
  owners still open in the page.
- The server opens only a URL that is exactly a GitHub pull request, and only for an owner with a rule.
- Links printed inside a terminal are not changed.
