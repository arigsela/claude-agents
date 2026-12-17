# tmux-orchestrator

One Claude Code session, the orchestrator, runs other Claude Code sessions, the agents, as panes
in the same tmux session: one agent per repo, ticket or PR. The orchestrator reads each agent's
screen and types replies into its prompt through tmux. Agents report back with SendMessage when
they have it loaded. Pane borders and the status bar show which agent is working, done, or
waiting on you.

```
┌──────────────────────────────┬─────────────────────────────────────────────┐
│                              │ ● aurora · working for orchestrator · 09:14 │
│                              │                                             │
│  orchestrator (Claude Code)  ├─────────────────────────────────────────────┤
│                              │ ! app-iam · needs you · 09:15               │
│                              │                                             │
│                              ├─────────────────────────────────────────────┤
│                              │ ✓ workflows · done · 09:12                  │
│                              │                                             │
└──────────────────────────────┴─────────────────────────────────────────────┘
 [demo] 0:claude*                                          agents ● ! ✓  09:16
```

Yellow `●` is working, red `!` needs you (a permission or trust prompt), green `✓` is done and
waiting at its prompt.

## What is in this folder

| File | Purpose |
|---|---|
| `SKILL.md` | What Claude follows when it acts as the orchestrator |
| `handover-template.md` | The shape of each agent's `HANDOVER.md` |
| `scripts/agents.sh` | `spawn`, `status`, `peek`, `send`, `watch`, `restart`, `stop` and the rest. Run `bash scripts/agents.sh help` |
| `scripts/agent-state-hook.sh` | Claude Code hook that records each session's state on its tmux pane, for the borders and status bar |
| `scripts/tmux-claude.sh` | The `tmux-claude` shell function that starts the orchestrator inside tmux |
| `scripts/pane-state.sh` | The one rule for a pane's state, shared by `agents.sh` and the board: dead or at a shell first, then prompts on the screen (trust, permission, question), then the hook's state and Claude's own status, then the screen's spinner |
| `board/` | The conversation board: a local web app and its `board.sh` launcher. See [The board](#the-board) |

This is a plain skill folder, not a marketplace plugin. `SKILL.md`, the hooks and the shell
function all call the scripts at the fixed path `~/.claude/skills/tmux-orchestrator/scripts/`,
and a plugin install lands under a versioned cache path instead.

## Requirements

| | Minimum | Tested |
|---|---|---|
| macOS | untested on older releases | 27.0.1 |
| bash | 3.2, the stock `/bin/bash` | 3.2.57 |
| tmux | 3.2 (`pane-border-lines`, used by `agents.sh layout`, arrived in 3.2) | 3.8 |
| jq | any 1.x | 1.8.1 |
| Claude Code | 2.1 (screen matching uses 2.1 wording) | 2.1.323, 2.1.326 |
| Terminal | UTF-8 and 256 colors | Ghostty |

## Setup on a Mac

### 1. Install tmux and jq

```bash
brew install tmux jq
tmux -V          # tmux 3.2 or newer
jq --version
```

No Homebrew yet: install it from https://brew.sh first. jq is needed by the state hook to read
the JSON Claude Code passes it.

### 2. Configure tmux (recommended)

Add to `~/.tmux.conf`:

```tmux
set -g mouse on                  # click a pane to focus it, scroll its history with the wheel
set -g history-limit 100000      # long Claude transcripts stay scrollable
set -s escape-time 10            # Esc reaches Claude at once; the 500ms default makes interrupts lag
set -g focus-events on

# Shift+Enter inserts a newline in Claude Code instead of submitting
set -g extended-keys on

# truecolor and extended keys for Ghostty; replace xterm-ghostty with what `echo $TERM` prints outside tmux
set -g default-terminal "tmux-256color"
set -as terminal-features ",xterm-ghostty:RGB"
set -as terminal-features ",xterm-ghostty:extkeys"

# flag windows where Claude rang the bell (it needs input)
set -g monitor-bell on
set -g bell-action any
```

If a tmux server is already running, load it with `tmux source-file ~/.tmux.conf`.

### 3. Put the skill where Claude Code finds it

```bash
git clone https://github.com/arigsela/claude-agents.git ~/git/claude-agents   # skip if already cloned
mkdir -p ~/.claude/skills
ln -s ~/git/claude-agents/skills/tmux-orchestrator ~/.claude/skills/tmux-orchestrator
ls ~/.claude/skills/tmux-orchestrator/scripts   # agent-state-hook.sh  agents.sh  tmux-claude.sh
```

The symlink means `git pull` updates the skill. If `~/.claude/skills/tmux-orchestrator` already
exists as a copied folder, move it aside before running `ln -s`, or the link is created inside it.

### 4. Add the `tmux-claude` shell function

```bash
cat >> ~/.zshrc <<'EOF'

# tmux-claude <session> [repo] [prompt]: start or reattach a tmux session running Claude Code
[ -f "$HOME/.claude/skills/tmux-orchestrator/scripts/tmux-claude.sh" ] && source "$HOME/.claude/skills/tmux-orchestrator/scripts/tmux-claude.sh"
EOF
source ~/.zshrc
tmux-claude --help
```

Usage: `tmux-claude [--attach] <session> [repo] [prompt]`. `repo` is a path, or a folder name under `~/git`.
When the conversation board is running, the session opens there and this terminal is left alone;
`--attach` (first argument only) attaches this terminal as before.
If your repos live elsewhere, pass the full path. An existing session is reattached as-is. When
Claude exits, the pane drops to a shell instead of closing the session. The function also works
when sourced from `~/.bashrc`.

### 5. Add the state hooks to `~/.claude/settings.json`

Four user-level hooks (UserPromptSubmit, Notification, Stop, PostToolUse) call
`agent-state-hook.sh`. It records `working`, `needs-you` or `done` on the session's tmux pane.
Outside tmux it exits at once, it never prints anything, and it always exits 0, so it is safe in
every Claude session.

This appends the hooks next to any you already have, and does nothing for an event that already
has them:

```bash
cp ~/.claude/settings.json ~/.claude/settings.json.bak 2>/dev/null || echo '{}' > ~/.claude/settings.json.bak
hook='bash "$HOME/.claude/skills/tmux-orchestrator/scripts/agent-state-hook.sh"'
jq --arg hook "$hook" '
  def add_hook($event; $arg; $extra):
    if any(.hooks[$event][]?.hooks[]?; .command | contains("agent-state-hook.sh")) then .
    else .hooks[$event] = ((.hooks[$event] // []) + [{hooks: [({type: "command", command: "\($hook) \($arg) 2>/dev/null; exit 0", timeout: 5} + $extra)]}])
    end;
  add_hook("UserPromptSubmit"; "prompt"; {})
  | add_hook("Notification"; "notify"; {})
  | add_hook("Stop"; "stop"; {})
  | add_hook("PostToolUse"; "tool"; {async: true})
' ~/.claude/settings.json.bak > ~/.claude/settings.json
```

<details>
<summary>The entries it adds, to edit by hand instead</summary>

Append each object to the existing array for that event under `"hooks"`, or create the array:

```json
{
  "hooks": {
    "UserPromptSubmit": [
      { "hooks": [ { "type": "command", "command": "bash \"$HOME/.claude/skills/tmux-orchestrator/scripts/agent-state-hook.sh\" prompt 2>/dev/null; exit 0", "timeout": 5 } ] }
    ],
    "Notification": [
      { "hooks": [ { "type": "command", "command": "bash \"$HOME/.claude/skills/tmux-orchestrator/scripts/agent-state-hook.sh\" notify 2>/dev/null; exit 0", "timeout": 5 } ] }
    ],
    "Stop": [
      { "hooks": [ { "type": "command", "command": "bash \"$HOME/.claude/skills/tmux-orchestrator/scripts/agent-state-hook.sh\" stop 2>/dev/null; exit 0", "timeout": 5 } ] }
    ],
    "PostToolUse": [
      { "hooks": [ { "type": "command", "command": "bash \"$HOME/.claude/skills/tmux-orchestrator/scripts/agent-state-hook.sh\" tool 2>/dev/null; exit 0", "timeout": 5, "async": true } ] }
    ]
  }
}
```

</details>

Without the hooks everything still works: state then comes from the screen text alone, and
borders stay grey.

### 6. Check it works

1. Start an orchestrator in a scratch session:

   ```bash
   tmux-claude demo ~/git/claude-agents
   ```

   Claude Code opens inside a tmux session named `demo`. A folder Claude has not opened before
   starts on the trust dialog; pick "Yes, I trust this folder".

2. Send that Claude any prompt, such as `say hi`, and wait for the answer. From a second terminal
   window (not inside tmux), check the hook state:

   ```bash
   tmux list-panes -a -F '#{session_name} #{pane_id} #{@state} #{@since}'
   # demo %0 done 09:14
   ```

   An empty state column means the hooks did not run: recheck step 5 and `command -v jq`.

3. In the orchestrator, ask:

   > Use tmux-orchestrator to spawn an agent named scratch in ~/git/claude-agents with the prompt "List the top-level folders, then wait at your prompt"

   A pane opens on the right with `scratch` on its border, yellow while it works and green when
   it is done. Ask "what is scratch doing?" and the orchestrator peeks at its screen.

4. Ask "stop all agents and close their panes", then exit the orchestrator with `/exit` and type
   `exit` at the shell that remains.

## Daily use

1. Write a `HANDOVER.md` in each directory an agent will work in: the task, the plan or ticket,
   and when to stop at a checkpoint. The default `spawn` prompt tells each agent to read and
   follow it, report to the orchestrator at every checkpoint, and never answer permission prompts.
2. Start the orchestrator from any terminal, inside tmux or not, with your request as the first
   message:

   ```bash
   tmux-claude handovers claude-agents "Use tmux-orchestrator to spin up agents for the handovers in ~/git/repo-a and ~/git/repo-b"
   ```

3. The orchestrator records its SendMessage name, spawns one pane per agent, and watches them in
   the background. It brings you each agent's checkpoint with a proposed reply, and sends it once
   you agree, or on its own where the plan already decides it.
4. Trust and permission prompts in agent panes are yours. The orchestrator tells you which pane;
   click it, or ask the orchestrator to `focus` it.

### Agent models

An orchestrator plans and judges reports, so it usually runs on your most capable model. Its
agents rarely need that, and `spawn` never passes the orchestrator's model on:

| Agent started with | Runs on |
|---|---|
| `spawn <name> <dir>` | `opus`, or the profile's `agent_model` |
| `spawn <name> <dir> --model sonnet` | `sonnet`: the orchestrator picks it for simple, mechanical tasks |
| `spawn <name> <dir> --model fable` | `fable`: only when you ask for it |

- `AGENT_MODEL=<name>` in the orchestrator's environment replaces the default for every spawn.
- `agents.sh status` has a MODEL column, and `agents.sh doctor` prints the command and model
  agents start with. `restart` keeps an agent's model.
- An orchestrator started from another Claude profile (`CLAUDE_CONFIG_DIR`) starts its agents
  with that profile's `claude_cmd` from `~/.claude/board/profiles.json`, so they use the same
  login. Give that entry `"agent_model": "sonnet"` to make its agents default to Sonnet.
- Agents that were running before this change show `-` and keep the model they started with.

### tmux keys

- The prefix is Ctrl-b. Press Ctrl-b, let go, then press the next key.
- Ctrl-b then an arrow key moves between panes. With `mouse on`, clicking works too.
- Ctrl-b then `z` zooms the current pane to full screen. Press it again to go back.
- Ctrl-b then a number switches tab. Ctrl-b then `w` lists every tab.
- Ctrl-b then `d` detaches. Everything keeps running. Come back with `tmux-claude <session>` or
  `tmux attach -t <session>`.

## The board

The board is a local web app in its own Chrome app window. It lists every Claude Code
conversation on this Mac and shows the selected one in a live tmux terminal. The list keeps
its order: orchestrators in the order their tmux sessions started, oldest first, each with its
agents in pane order, then the conversations outside tmux. A change of state recolours a dot and
never moves a row; the badge and Next waiting find the ones that need you.
It needs `uv` and Google Chrome. The hooks from setup step 5 give it exact states.

The dot by each name (hover it for the meaning):

| Dot | Means |
|---|---|
| Red | A permission, trust or question prompt waits in the terminal |
| Orange | Its last reply starts `NEEDS_YES`, `NEEDS_CONTEXT` or `BLOCKED`: it asks you something |
| Green | Its turn ended and nothing of its own is running: it is yours |
| Blue with a check | Its last reply starts `DONE` |
| Yellow | Working |
| Hollow grey ring | An orchestrator waiting on its agents: one of them is working, or its last reply starts `WAITING` |
| Dim green | An agent waiting on its orchestrator |
| Grey | Ended |

Red and orange rows always count in the Dock badge. Green and blue ones count until you open them.
Orchestrators start each reply with a status word (`SKILL.md`, "Ending a turn"). One that writes
none is still told apart: while any of its agents is working it shows the hollow ring and a note
such as "2 agents working", unless its last reply ends with a question, which keeps it green.

Ended today lists orchestrators only. An agent that ended is restarted from its orchestrator.
It shows one line per session, takes at most a quarter of the sidebar and scrolls past that.
Hover a line for its resume command. Click the heading to hide or show the list; the board
remembers that choice.

The top bar shows plan usage per profile: the weekly limit, and the 5-hour one when Claude Code
reports it. Each shows how much is left, a bar with a tick for how much of the week (or 5 hours)
has gone by, and when it resets, with a countdown. The bar turns orange when you are using it
faster than the time passes. The figures cover all models together: Claude Code reports no
per-model limit to status lines, so there is no figure for one model alone. They come from the
JSON Claude Code sends its status line, which the claude-console handler saves under
`/tmp/claude-console/sessions`; without that handler the bar says "no data yet". On the right: how many conversations need you, are working
or are done, and how many PRs are ready.

A conversation that opened a PR gets a label for it while the PR is open and not a draft
(Claude Code records each PR it opens in the transcript). Green: checks passed or there are
none. Yellow: checks running. Red: a check failed. Click it to open the PR. The board asks `gh`
with its active account, at most every 2 minutes per PR. Only PRs it reads as open show:
merged, closed and draft PRs show nothing, and so do PRs that account cannot read.

New starts an orchestrator without a terminal: give it a name (the tmux session name), a folder
(a path, or a folder name under `~/git`; the list offers the folders of the board's conversations
and those under `~/git`), a profile when you have more than one, and an optional first message.
It does what `tmux-claude` does, then opens the new conversation. A name that is already on the
board opens that conversation instead of starting anything.

Rename (on an orchestrator row) changes both of its names: the tmux session name, which is the
heading of its group, and Claude Code's session name, which is the row's title. Type a new name in
the box that opens (Enter renames, Esc cancels); it follows the same rule as New. The board renames
the tmux session, then types `/rename <name>` and Enter into the conversation, but only when Claude
waits at its own prompt with nothing on its input line. If Claude is working, shows a trust,
permission or question prompt, has text typed on its input line, or no longer runs, only the tmux
session is renamed and the board says to type `/rename <name>` yourself when it is idle. A name that
another tmux session already holds is refused and nothing changes. `agents.sh` reads the Claude
session name live from the pane, so a renamed session keeps working.

Shell (top right, or Ctrl+`) opens a shell panel under the terminal, for commands you run
yourself next to a conversation: `aws`, `tofu`, `git` and the like. It is your login shell in a
tmux session named `board-shell`, so it has your usual `PATH`, aliases and functions.

- The first shell starts in the open conversation's folder, or your home folder when none is open.
- `+` adds a tab in the open conversation's folder. A tab shows its folder, and the command while
  one runs. `exit` closes a tab.
- Hiding the panel, closing the board or restarting its server leaves the shells running: a long
  command carries on, and the panel shows it again when you come back.
- Drag the bar between the conversation and the shell to resize it. Double-click the bar for the default size.

Selecting text in either terminal copies it: drag over it, and it is on the clipboard when you
let go (the highlight goes, and the board says "Copied"). Paste with Cmd+V. This needs tmux's
`set-clipboard` at `external` or `on`.

The top bar says what your conversations have scheduled, for example "2 scheduled · next 9:47 AM":
a background command that sleeps until its time, a `/loop` wake-up, or a cron job set in the
session. Click it for the list (time, conversation, a one-line label); click an entry to open that
conversation. The conversation's row carries a clock with its next time. Cloud scheduled tasks do
not run on this Mac and are not listed.

Cmd+click a file path in either terminal to read that file, formatted, in its own window: Markdown
with headings, tables and task lists; `.tsv` and `.csv` as a table; `.txt` as plain text. A path
that wraps over several lines is found from any of its lines. The window loads the file again
when it changes. The board shows only those file types, only under your home folder, and no
dot-folder other than `.claude`, `.github` and `.superpowers`.

Drag a group by its heading to move it. The order is kept in `~/.claude/board/order.json`, new
groups appear at the bottom, and Reset order goes back to the order the sessions started in.

Open PRs, at the foot of the sidebar, lists every open pull request your conversations opened,
under the orchestrator and the agent that opened it. A PR stays on the list after its agent or its
orchestrator ends, until it is merged or closed, so the list is the same in the morning as it was
the night before. Each line has:

- a dot for its checks: green pass, yellow running, red fail, grey none;
- its number, which opens it on GitHub;
- its repository and the agent, which opens that agent's conversation while it is on the board;
- `draft`, and its review: `approved`, `changes` (changes requested) or `review` (waiting for one).

The heading folds the list. The board asks `gh` about each PR about every two minutes, so `gh`
must be logged in to an account that can read the repository. PRs it cannot read are counted
under the list ("2 more that gh cannot read") and not shown. A PR opened by hand, outside a
conversation the board saw, is not listed. The list is kept in `~/.claude/board/open-prs.json`.

A PR link opens in the Chrome profile the board runs in. To send one GitHub owner's PRs to
another Chrome profile (a work profile, say), list the owner in `~/.claude/board/links.json`:

```json
[{"owner": "acme", "chrome_profile": "Profile 2"}]
```

`chrome_profile` is the profile's folder name (open `chrome://version` in that profile and read
the last part of Profile Path) or the email address of the profile's account. For a listed owner
the board's server opens the link, with `open -na "Google Chrome"`; it hands Chrome nothing but
a GitHub pull request URL. Owners not listed open as before. The file is read again on every
poll, so a change needs no restart.

First run: this starts the server if it is not running and opens the window.

```bash
bash ~/.claude/skills/tmux-orchestrator/board/board.sh open
```

Then choose Install from Chrome's window menu to get a Dock icon. After that, `open` opens the
installed app while the server knows its login cookie is good. Otherwise it opens a window
through the login link again, which logs the installed app in too. `board.sh` with no command
does the same as `open`.

If a board window says to log in again, run this; it opens the board through the login link:

```bash
bash ~/.claude/skills/tmux-orchestrator/board/board.sh login
```

Start it at login (a LaunchAgent that restarts the server if it stops), or remove that again:

```bash
bash ~/.claude/skills/tmux-orchestrator/board/board.sh install
bash ~/.claude/skills/tmux-orchestrator/board/board.sh uninstall
```

`install` writes `~/Library/LaunchAgents/local.tmux-orchestrator.board.plist`. Without it,
`board.sh start`, `stop` and `status` run the server in the background. The server logs to
`~/.claude/board/board.log`. The page is at `http://board.localhost:18490`; set `BOARD_PORT`
to change the port.

Security model:

- The shell panel has its own WebSocket, `/ws/shell`, behind the same cookie and Origin checks as
  the page's. It attaches only to the `board-shell` session, and a tab is selected only by an id
  that session lists.
- New starts Claude in a folder the page names. That adds no power: the page already gives a
  terminal. The server still checks every field: the name matches `[A-Za-z0-9_-]`, the folder
  exists, the profile is one from `profiles.json`, and every word of the command is quoted, so a
  first message cannot run as shell. A first message cannot start with `-`.
- The server's only outside calls are `gh pr view`, for PR links found in transcripts that match
  `https://github.com/<owner>/<repo>/pull/<number>`. Only the PR's number, repository, state and
  check result reach the page, never its title.
- Plan usage reads only `session_id` and `rate_limits` from the status-line files, and only when
  their folder belongs to you.

- The server listens on loopback only, on both `127.0.0.1` and `[::1]`, because Chrome tries
  `[::1]` first for `board.localhost`. If another process already holds the port on either
  address, the board does not start: a browser could reach that process as the board. It logs
  `board not started: cannot listen on ...` in `board.log`. The page lives at
  `http://board.localhost:<port>`: Chrome resolves every `*.localhost` name to this Mac by itself.
- A random token in `~/.claude/board/token` (mode 0600) is exchanged once for an `HttpOnly`,
  `SameSite=Strict` cookie scoped to `board.localhost`. Each time a window loads the
  board, the cookie is renewed for 30 days. The server reads the token once at startup. To
  rotate it, run `board.sh stop`, delete the file, then run `board.sh start`; under the
  LaunchAgent, run `board.sh uninstall`, delete the file, then `board.sh install`. Then run
  `board.sh login`.
- Two addresses, one key each. On `board.localhost:<port>` only the cookie counts. On
  `127.0.0.1:<port>` only the token as a `Bearer` header counts: that is how `board.sh` calls
  the server. A browser that opens `127.0.0.1:<port>` is sent to `board.localhost`, and no
  cookie is ever set for `127.0.0.1`. Any other `Host` is refused.
- On `board.localhost`, every API call and the WebSocket need the cookie, and only `/healthz`,
  `/login` and the static files are open. A WebSocket, and any request that changes something,
  must come from `http://board.localhost:<port>` (its `Origin`).
- On `127.0.0.1`, a call with the `Bearer` token needs no `Origin`: `board.sh`'s `POST /api/open`
  sends none. Without the token, `/healthz` answers, the page and the static files redirect to
  `board.localhost`, and everything else is refused. `/login` always redirects there, so no
  cookie is ever set for `127.0.0.1`.
- The page cannot be framed. It sends only pane ids, session names, Claude session ids, outside
  row keys and keystrokes, never a command line.
- Rename types only `/rename <name>` and Enter, with the name checked by the rule New uses, into a
  listed orchestrator's root pane, and only when the pane shows Claude at its idle prompt with an
  empty input line. It runs `tmux rename-session` and `tmux send-keys` as argument lists, and never
  writes Claude Code's session files or transcripts.
- A click on an outside row runs `ps`, then `osascript` (Ghostty) or `open -a` (other apps), only
  for a process the current board lists outside tmux. The tty goes to the script as an argument,
  never as script text.
- Why `board.localhost`: browsers do not isolate cookies by port. On `127.0.0.1`, every page
  you opened at `http://127.0.0.1:<any port>` (a dev server, a `kubectl port-forward`) would
  receive the board's cookie, which is a shell login. On `board.localhost` only that name
  receives it. Residual risk: a server you run as `board.localhost:<another port>` would
  receive it too. Do not serve anything else under `board.localhost`.

Extra Claude profiles (another `CLAUDE_CONFIG_DIR`, with its own launcher command) go in
`~/.claude/board/profiles.json`, a local file that is never committed. `claude` (`~/.claude`)
is always there. `home` may start with `~/`; `claude_cmd` is a full path.

```json
[
  { "name": "client", "home": "~/.claude-client", "claude_cmd": "/opt/homebrew/bin/claude-client",
    "agent_model": "sonnet" }
]
```

A missing or invalid file leaves only `claude`, and the board logs one line. `agent_model` is
optional and only `agents.sh` reads it: see "Agent models" above.

Limits:

- Most elicitation dialogs (question forms) show as needs-you, but you answer them in the terminal.
- A conversation running outside tmux is listed, marked "outside tmux", and cannot be opened in
  the app. A click on it brings its own terminal forward instead:
  - Ghostty: its exact tab, found by its tty through Ghostty's AppleScript. The first click makes
    macOS ask whether the board may control Ghostty. Allow it there, or later in System
    Settings, Privacy & Security, Automation.
  - VS Code's terminal: the VS Code window that has its folder open, found in VS Code's own
    window list (`storage.json`). Pick the terminal tab there. If that list is out of date,
    VS Code may open the folder in a new window.
  - Any other app: that app comes forward.
- The window size follows the client used last. If Ghostty is attached to the same session as
  the board, its view resizes when the board's does.
- Selecting a pane changes that window's active pane for every client, Ghostty's included.
- The shell panel's scrollback starts again each time the panel is shown; tmux keeps the history
  (prefix `[`). Two board windows showing the shell share one view, at the smaller window's size.
- PR states come from the active `gh` account. A PR in a repository that account cannot read
  shows no label until `gh` is switched to one that can.
- Needs-you rows no longer move to the top of the list. Their colour, the badge and Next waiting
  find them.

When the board is running, `tmux-claude` opens new sessions in it and leaves its terminal alone.
`tmux-claude --attach` keeps the old behaviour and attaches that terminal.

## Mac notes

- Closing the lid sleeps the Mac and pauses every agent. Nothing is lost; a request that was in
  flight may need a nudge. To stop idle sleep while the lid is open, run `caffeinate -i` in a
  spare terminal tab.
- The scripts are written for the stock `/bin/bash` 3.2 (no associative arrays), so Homebrew bash
  is not needed. They also run under bash 5.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `tmux-claude: command not found` | Step 4, then open a new terminal or `source ~/.zshrc` |
| `agents.sh: not inside tmux and ORCH_PANE is unset` | The orchestrator is not in tmux. Start it with `tmux-claude`. From a Claude session outside tmux, prefix commands with `ORCH_PANE=%<id>` (find it with `tmux list-panes -a -F '#{pane_id} #{session_name} #{b:pane_current_path}'`) |
| `agents.sh layout` fails with `invalid option: pane-border-lines` | tmux is older than 3.2. `brew upgrade tmux`, then end the old sessions so the old tmux server exits and the next one starts on the new version |
| Borders stay grey, `status` shows `no hooks` | Step 5 not applied, or jq not on `PATH` for Claude. Claude Code picks up settings changes on a running session's next prompt (seen on 2026-11-13, not guaranteed); restart the agent if not |
| A pane never turns red at a permission prompt | The hook matches "permission" in the Notification payload. Check the `Limits` section of `SKILL.md` |
| An agent pane shows `dead` | Ask the orchestrator to restart it (`agents.sh restart <name>`, or `--fresh` if it closed at the trust dialog) |
| You ran tmux commands in a plain terminal and see nothing | The session is detached: `tmux attach -t <session>` |

Never run `tmux kill-server` to clean up: it ends every tmux session on the machine. Stop agents
with the orchestrator's `stop` and `kill`, then `/exit` the orchestrator.

## Uninstall

```bash
rm ~/.claude/skills/tmux-orchestrator      # removes the symlink only
cp ~/.claude/settings.json ~/.claude/settings.json.bak
jq 'if .hooks then .hooks |= (with_entries(.value |= map(select(any(.hooks[]?; .command | contains("agent-state-hook.sh")) | not))) | with_entries(select(.value | length > 0))) else . end' \
  ~/.claude/settings.json.bak > ~/.claude/settings.json
```

Then delete the two `tmux-claude` lines from `~/.zshrc`.

## Limits

State detection, what was verified against live panes and what only against simulated screens,
is listed under `Limits` in [`SKILL.md`](./SKILL.md).
