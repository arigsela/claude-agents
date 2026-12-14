#!/usr/bin/env bash
# One rule for a tmux pane's state, shared by agents.sh and the conversation board.
#   pane-state.sh <pane_id>[=<claude_status>] ...   prints "<pane_id><TAB><state>" per argument, in order
# State is one of: dead shell trust permission question working idle. Always exits 0.
# "=<claude_status>" (may be empty) is the status from Claude's session file; without "=", the live
# session file whose tmux ends in ".<pane_id>" supplies it.
# Sourced, it only defines pane_state <pane_id> [claude_status]. Written for macOS /bin/bash 3.2.

# Session folders: $CLAUDE_SESSION_DIRS (space-separated) replaces the list; otherwise
# ~/.claude/sessions plus <home>/sessions for each profile in $BOARD_STATE_DIR/profiles.json.
_ps_session_dirs() {
  local pf="${BOARD_STATE_DIR:-$HOME/.claude/board}/profiles.json" h
  if [ -n "${CLAUDE_SESSION_DIRS:-}" ]; then printf '%s\n' $CLAUDE_SESSION_DIRS; return; fi
  printf '%s\n' "$HOME/.claude/sessions"
  [ -f "$pf" ] || return 0
  jq -r '.[]? | .home? // empty' "$pf" 2>/dev/null | while IFS= read -r h; do
    case "$h" in "~/"*) h="$HOME/${h#\~/}" ;; esac
    printf '%s\n' "$h/sessions"
  done
}

# Prints "<pane_id><TAB><status>" for every live session file, oldest first. One jq call covers all files;
# if it fails (a malformed or half-written file), retry one file at a time and skip the bad ones.
_ps_live_table() {
  local d f files=() pid start tm status out o q='select(.tmux != null and .pid != null) | [.pid, .procStart, .tmux, (.status // ""), (.updatedAt // 0)] | @tsv'
  while IFS= read -r d; do
    for f in "$d"/*.json; do [ -f "$f" ] && files+=("$f"); done
  done < <(_ps_session_dirs)
  [ "${#files[@]}" -gt 0 ] || return 0
  if ! out=$(jq -r "$q" "${files[@]}" 2>/dev/null); then
    out=""
    for f in "${files[@]}"; do
      if o=$(jq -r "$q" "$f" 2>/dev/null) && [ -n "$o" ]; then out="$out$o"$'\n'; fi
    done
  fi
  [ -n "$out" ] || return 0
  printf '%s\n' "$out" | grep -v '^$' | sort -t "$(printf '\t')" -k5,5n |
  while IFS="$(printf '\t')" read -r pid start tm status _; do
    [ "$(TZ=UTC LC_ALL=C ps -o lstart= -p "$pid" 2>/dev/null | sed -E 's/ +$//')" = "$start" ] || continue
    printf '%s\t%s\n' "${tm##*.}" "$status"
  done
}

# Status of the newest live session file for a pane ("" when none)
_ps_status_of() {
  _ps_live_table | awk -F"$(printf '\t')" -v i="$1" '$1 == i {s = $2} END {print s}'
}

# pane_state <pane_id> [claude_status]
pane_state() {
  local id="$1" cstatus="${2:-}" cmd screen dead
  # called with one argument: look up the pane's live session status; with two (even empty), use it as given
  [ $# -ge 2 ] || cstatus=$(_ps_status_of "$id")
  dead=$(tmux display -p -t "$id" '#{pane_dead}' 2>/dev/null) || { echo dead; return; }
  # tmux 3.8 prints nothing and exits 0 for a pane id that no longer exists
  [ -z "$dead" ] || [ "$dead" = 1 ] && { echo dead; return; }
  cmd=$(tmux display -p -t "$id" '#{pane_current_command}' 2>/dev/null)
  case "$cmd" in
    zsh|bash|sh|fish|-zsh|-bash|login)
      # a shell with no child process is at its prompt; with a child it is running something
      pgrep -P "$(tmux display -p -t "$id" '#{pane_pid}')" >/dev/null 2>&1 || { echo shell; return; } ;;
  esac
  # visible screen only: scrollback keeps stale spinner lines from earlier redraws
  screen=$(tmux capture-pane -p -J -t "$id" 2>/dev/null | grep -v '^[[:space:]]*$' | tail -n 15 || true)
  if grep -qE "Do you trust|trust this folder|Claude Code'll be able to read" <<<"$screen"; then echo trust; return; fi
  if grep -qE 'Do you want to (proceed|make this edit|create|allow|run)|Esc to cancel|Enter to confirm' <<<"$screen"; then echo permission; return; fi
  # AskUserQuestion form footer (Claude Code 2.1.345); elicitation dialogs count only if they show it too
  if grep -qE 'to navigate · enter to select · esc to cancel' <<<"$screen"; then echo question; return; fi
  # state recorded by agent-state-hook.sh, when the agent's Claude Code has the hooks loaded
  case "$(tmux show -pv -t "$id" @state 2>/dev/null || true)" in
    needs-you) echo permission; return ;;
  esac
  # Claude's own status beats a stale hook "done" (a Stop hook can be missed)
  [ "$cstatus" = busy ] && { echo working; return; }
  case "$(tmux show -pv -t "$id" @state 2>/dev/null || true)" in
    done) echo idle; return ;;
    working)
      # an interrupt (Esc) fires no Stop hook, so trust the screen over a stale "working"
      grep -qE 'Interrupted · What should Claude do' <<<"$screen" && { echo idle; return; }
      echo working; return ;;
  esac
  if grep -qE '…[^)]*\([^)]*([0-9]+s|tokens)|esc to interrupt' <<<"$screen"; then echo working
  else echo idle; fi
}

_ps_main() {
  local arg id st table="" have_table=0 TAB
  TAB=$(printf '\t')
  for arg in "$@"; do
    id="${arg%%=*}"
    case "$arg" in
      *=*) st=$(pane_state "$id" "${arg#*=}") ;;
      *)
        if [ "$have_table" = 0 ]; then table=$(_ps_live_table); have_table=1; fi
        st=$(pane_state "$id" "$(printf '%s\n' "$table" | awk -F"$TAB" -v i="$id" '$1 == i {s = $2} END {print s}')") ;;
    esac
    printf '%s\t%s\n' "$id" "$st"
  done
  return 0
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then _ps_main "$@"; exit 0; fi
