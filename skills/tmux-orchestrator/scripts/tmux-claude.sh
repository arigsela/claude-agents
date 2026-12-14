# tmux-claude: start, or reattach to, a tmux session running Claude Code in a repo.
# Sourced from ~/.zshrc or ~/.bashrc. Works in zsh and bash.
#
#   tmux-claude [--attach] <session> [repo] [prompt]
#
#   --attach force today's behaviour: attach (or switch-client) this terminal. Only as the first argument.
#   session  tmux session name, e.g. ifs-665
#   repo     a path, or a folder name under ~/git (default: current directory)
#   prompt   optional first message for Claude, e.g.
#            "Use tmux-orchestrator to spin up agents for the handovers in ~/git/a and ~/git/b"
#
# An existing session is reattached as-is; repo and prompt are ignored.
# When the conversation board is running (board.sh ping succeeds), the session is created detached and
# opened in the board instead of attaching this terminal. TMUX_CLAUDE_BOARD overrides the board.sh path.
# When Claude exits, the pane drops to a shell instead of closing the session.

tmux-claude() {
  local attach=0
  if [ "${1:-}" = "--attach" ]; then attach=1; shift; fi

  if [ $# -lt 1 ] || [ "$1" = "-h" ] || [ "$1" = "--help" ]; then
    echo "usage: tmux-claude [--attach] <session> [repo] [prompt]"
    echo "  repo: a path or a folder under ~/git (default: current directory)"
    echo "  prompt: optional first message for Claude"
    echo "  --attach: attach this terminal even when the board is running"
    [ $# -ge 1 ]; return
  fi

  local session="$1" repo="${2:-$PWD}" prompt="${3:-}" dir cmd
  local claude_cmd="${TMUX_CLAUDE_CMD:-claude}"   # overridable for testing
  local board_sh="${TMUX_CLAUDE_BOARD:-$HOME/.claude/skills/tmux-orchestrator/board/board.sh}"

  if tmux has-session -t "=$session" 2>/dev/null; then
    echo "tmux-claude: session '$session' already exists, reattaching"
  else
    if [ -d "$repo" ]; then dir="$repo"
    elif [ -d "$HOME/git/$repo" ]; then dir="$HOME/git/$repo"
    else echo "tmux-claude: no directory '$repo' (also tried ~/git/$repo)" >&2; return 1
    fi
    dir=$(cd "$dir" && pwd)

    # -n names the Claude session after the tmux session: hooks pass it on as session_title,
    # so the Harness dial and the session list show it instead of the folder name
    cmd="$claude_cmd -n $(printf '%q' "$session")"
    [ -n "$prompt" ] && cmd="$cmd $(printf '%q' "$prompt")"
    # trailing shell keeps the session alive after Claude exits
    tmux new-session -d -s "$session" -c "$dir" -n claude "$cmd; exec \${SHELL:-/bin/zsh} -l" || return
    # marks the session as an orchestrator for the board, which still lists it after Claude exits
    tmux set-option -t "=$session:" @tmux_claude 1 >/dev/null 2>&1
    echo "tmux-claude: started '$session' in $dir"
  fi

  # board running: it opens the session in its terminal; this terminal is left alone
  if [ "$attach" -eq 0 ] && [ -f "$board_sh" ] && bash "$board_sh" ping >/dev/null 2>&1; then
    if bash "$board_sh" open "$session" >/dev/null 2>&1; then
      echo "tmux-claude: opened '$session' in the board"
      return 0
    fi
    echo "tmux-claude: the board couldn't open '$session', attaching here"
  fi

  if [ -n "${TMUX:-}" ]; then
    tmux switch-client -t "=$session"   # already inside tmux: switch instead of nesting
  else
    tmux attach -t "=$session"
  fi
}
