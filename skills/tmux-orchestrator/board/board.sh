#!/bin/bash
# board.sh: start, stop, open and install the conversation board (bash 3.2).
#   ping | start | stop | status | open [session] | login | install | uninstall
set -euo pipefail

DIR="$(cd "$(dirname "$0")" && pwd)"
PORT=${BOARD_PORT:-18490}
case "$PORT" in
  ''|*[!0-9]*) echo "board.sh: BOARD_PORT must be digits only, got '$PORT'" >&2; exit 2 ;;
esac
if [ "${#PORT}" -gt 5 ] || [ "$PORT" -lt 1024 ] || [ "$PORT" -gt 65535 ] || [ "$PORT" -eq 18473 ]; then
  echo "board.sh: BOARD_PORT must be 1024-65535 and not 18473, got '$PORT'" >&2
  exit 2
fi
STATE=${BOARD_STATE_DIR:-$HOME/.claude/board}
LABEL=local.tmux-orchestrator.board
AGENTS_DIR=${LAUNCH_AGENTS_DIR:-$HOME/Library/LaunchAgents}
PLIST="$AGENTS_DIR/$LABEL.plist"
WAIT_SECS=${BOARD_WAIT_SECS:-10}
BASE="http://127.0.0.1:$PORT"         # board.sh's own calls: Bearer token, no name lookup
PAGE="http://board.localhost:$PORT"   # every window: the cookie is scoped to board.localhost

ping_board() {
  local out
  out=$(curl -fsS --max-time 1 "$BASE/healthz" 2>/dev/null) || return 1
  [ "$out" = ok ] || return 1
  echo ok
}

wait_ping() {
  local i=0 max=$((WAIT_SECS * 5))
  while [ "$i" -lt "$max" ]; do
    ping_board >/dev/null && return 0
    sleep 0.2
    i=$((i + 1))
  done
  ping_board >/dev/null
}

launchd_loaded() {
  launchctl print "gui/$(id -u)/$LABEL" >/dev/null 2>&1
}

# True only when the pid file names a live process that is this board (a stale pid may be reused).
pid_alive() {
  [ -f "$STATE/board.pid" ] || return 1
  local pid cmd
  pid=$(cat "$STATE/board.pid")
  case "$pid" in ''|*[!0-9]*) return 1 ;; esac
  kill -0 "$pid" 2>/dev/null || return 1
  cmd=$(ps -o command= -p "$pid" 2>/dev/null) || return 1
  case "$cmd" in *"-m board"*"--port $PORT"*) return 0 ;; esac
  return 1
}

cmd_start() {
  if ping_board >/dev/null; then return 0; fi
  mkdir -p "$STATE"
  # --frozen: use uv.lock as it is, never re-lock (no network when the board starts)
  nohup uv run --frozen --project "$DIR" python -m board --port "$PORT" >>"$STATE/board.log" 2>&1 &
  echo "$!" >"$STATE/board.pid"
  if ! wait_ping; then
    echo "board did not answer on $BASE within ${WAIT_SECS}s; see $STATE/board.log" >&2
    return 1
  fi
}

cmd_stop() {
  if launchd_loaded; then
    echo "managed by launchd: run board.sh uninstall" >&2
    return 1
  fi
  if pid_alive; then
    local pid i=0
    pid=$(cat "$STATE/board.pid")
    pkill -TERM -P "$pid" 2>/dev/null || true  # uv run may have a child
    kill -TERM "$pid" 2>/dev/null || true
    while [ "$i" -lt 50 ] && kill -0 "$pid" 2>/dev/null; do
      sleep 0.1
      i=$((i + 1))
    done
    if kill -0 "$pid" 2>/dev/null; then kill -KILL "$pid" 2>/dev/null || true; fi
  fi
  rm -f "$STATE/board.pid"
  echo stopped
}

cmd_status() {
  if launchd_loaded; then
    echo "running (launchd)"
  elif pid_alive; then
    echo "running (pid $(cat "$STATE/board.pid"))"
  else
    echo stopped
  fi
}

# A Chrome app window at the login link: the server sets the cookie, which the installed app shares.
open_login() {
  open -na "Google Chrome" --args --app="$PAGE/login?t=$1"
}

# True while the server knows the cookie it last set is good for an hour or more. It can't see the browser's
# cookies, so after a restart, or 30 days without opening the board, this is false.
cookie_fresh() {
  curl -fsS --max-time 2 -H "Authorization: Bearer $1" "$BASE/api/cookie" 2>/dev/null | grep -q '"fresh": *true'
}

cmd_login() {
  local token
  cmd_start
  token=$(cat "$STATE/token")
  [ "${BOARD_NO_WINDOW:-}" = 1 ] && return 0
  open_login "$token"
}

cmd_open() {
  local session=${1:-} token
  cmd_start
  token=$(cat "$STATE/token")
  if [ -n "$session" ]; then
    # the server waits up to 8 s for a session Claude has only just started
    curl -fsS --max-time 15 -X POST "$BASE/api/open" \
      -H "Authorization: Bearer $token" -H 'Content-Type: application/json' \
      --data "$(printf '{"session": "%s"}' "$(printf %s "$session" | sed 's/\\/\\\\/g; s/"/\\"/g')")" >/dev/null
  fi
  [ "${BOARD_NO_WINDOW:-}" = 1 ] && return 0
  local app="$HOME/Applications/Chrome Apps.localized/Conversation board.app"
  # The installed app can't be handed the login link: open it only while its cookie is known good, else log in
  if [ -d "$app" ] && cookie_fresh "$token"; then
    open "$app"
  else
    open_login "$token"
  fi
}

xml_escape() {
  printf %s "$1" | sed 's/&/\&amp;/g; s/</\&lt;/g; s/>/\&gt;/g'
}

# PATH for launchd: tool folders found now, then the system ones, deduplicated.
build_path() {
  local out="" d c p
  for c in claude tmux uv; do
    p=$(command -v "$c" 2>/dev/null) || continue
    d=$(dirname "$p")
    case ":$out:" in *":$d:"*) ;; *) out="${out:+$out:}$d" ;; esac
  done
  for d in /opt/homebrew/bin /usr/bin /bin /usr/sbin /sbin; do
    case ":$out:" in *":$d:"*) ;; *) out="${out:+$out:}$d" ;; esac
  done
  printf %s "$out"
}

write_plist() {
  local uv_bin
  uv_bin=$(command -v uv 2>/dev/null) || uv_bin=/opt/homebrew/bin/uv
  mkdir -p "$AGENTS_DIR" "$STATE"
  {
    cat <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$(xml_escape "$uv_bin")</string>
    <string>run</string>
    <string>--frozen</string>
    <string>--project</string>
    <string>$(xml_escape "$DIR")</string>
    <string>python</string>
    <string>-m</string>
    <string>board</string>
    <string>--port</string>
    <string>$PORT</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>WorkingDirectory</key><string>$(xml_escape "$DIR")</string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key><string>$(xml_escape "$(build_path)")</string>
    <key>HOME</key><string>$(xml_escape "$HOME")</string>
PL
    if [ -n "${BOARD_STATE_DIR:-}" ]; then
      echo "    <key>BOARD_STATE_DIR</key><string>$(xml_escape "$BOARD_STATE_DIR")</string>"
    fi
    cat <<PL
  </dict>
  <key>StandardOutPath</key><string>$(xml_escape "$STATE")/board.log</string>
  <key>StandardErrorPath</key><string>$(xml_escape "$STATE")/board.log</string>
</dict>
</plist>
PL
  } >"$PLIST"
}

cmd_install() {
  uv sync --project "$DIR"
  write_plist
  plutil -lint "$PLIST" >/dev/null
  launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
  local n=1
  until launchctl bootstrap "gui/$(id -u)" "$PLIST" 2>/dev/null; do
    if [ "$n" -ge 5 ]; then
      echo "board.sh: launchctl bootstrap failed after 5 tries; try board.sh uninstall, then install" >&2
      return 1
    fi
    n=$((n + 1))
    sleep 1
  done
  if ! wait_ping; then
    echo "installed, but the board did not answer on $BASE within ${WAIT_SECS}s; see $STATE/board.log" >&2
    return 1
  fi
  echo installed
}

cmd_uninstall() {
  launchctl bootout "gui/$(id -u)" "$PLIST" 2>/dev/null || true
  rm -f "$PLIST"
  echo uninstalled
}

case "${1:-open}" in
  ping) ping_board ;;
  start) cmd_start ;;
  stop) cmd_stop ;;
  status) cmd_status ;;
  open) cmd_open "${2:-}" ;;
  login) cmd_login ;;
  install) cmd_install ;;
  uninstall) cmd_uninstall ;;
  *) echo "usage: board.sh ping|start|stop|status|open [session]|login|install|uninstall" >&2; exit 2 ;;
esac
