#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TARGETS="agy,claude,codex,pi"
DRY_RUN=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --targets) TARGETS="$2"; shift 2 ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help)
      echo "Usage: ./install.sh [--targets agy,claude,codex,pi] [--dry-run]"
      exit 0
      ;;
    *) echo "Unknown arg: $1" >&2; exit 1 ;;
  esac
done

run() {
  if [[ "$DRY_RUN" -eq 1 ]]; then
    echo "[dry-run] $*"
  else
    "$@"
  fi
}

echo "==> Installing AgentFork CLI wrapper -> ~/.local/bin/agentfork"
run mkdir -p "$HOME/.local/bin" "$HOME/.config/agentfork"
if [[ "$DRY_RUN" -eq 0 ]]; then
  cat > "$HOME/.local/bin/agentfork" <<EOF
#!/usr/bin/env bash
PYTHONPATH="$REPO_DIR/src\${PYTHONPATH:+:\$PYTHONPATH}" exec python3 -m agentfork.cli "\$@"
EOF
  chmod +x "$HOME/.local/bin/agentfork"
else
  echo "[dry-run] write ~/.local/bin/agentfork"
fi

if [[ ! -f "$HOME/.config/agentfork/config.json" ]]; then
  echo "==> Creating default ~/.config/agentfork/config.json"
  run cp "$REPO_DIR/config/agentfork.example.json" "$HOME/.config/agentfork/config.json"
fi

IFS=',' read -ra TARGET_ARR <<< "$TARGETS"
for t in "${TARGET_ARR[@]}"; do
  case "$t" in
    agy)
      echo "==> Linking AgentFork skill for agy (~/.agents/skills/agentfork)"
      run mkdir -p "$HOME/.agents/skills"
      run ln -sfn "$REPO_DIR/skills/agentfork" "$HOME/.agents/skills/agentfork"
      echo "    Tip: to route agy hooks through AgentFork, point ~/.gemini/config/hooks.json commands to:"
      echo "      PreToolUse:     ~/.local/bin/agentfork hook agy pre-tool-use"
      echo "      PostInvocation: ~/.local/bin/agentfork hook agy post-invocation"
      ;;
    claude)
      echo "==> Linking AgentFork skill for claude (~/.claude/skills/agentfork)"
      run mkdir -p "$HOME/.claude/skills"
      run ln -sfn "$REPO_DIR/skills/agentfork" "$HOME/.claude/skills/agentfork"
      echo "    Tip: add PostToolUse/Stop hook in ~/.claude/settings.json -> ~/.local/bin/agentfork hook claude stop"
      ;;
    codex)
      echo "==> Linking AgentFork skill for codex (~/.agents/skills/agentfork)"
      run mkdir -p "$HOME/.agents/skills"
      run ln -sfn "$REPO_DIR/skills/agentfork" "$HOME/.agents/skills/agentfork"
      ;;
    pi)
      echo "==> Installing Pi extension (~/.pi/agent/extensions/agentfork-guard.ts)"
      run mkdir -p "$HOME/.pi/agent/extensions" "$HOME/.pi/agent/skills"
      run ln -sfn "$REPO_DIR/src/agentfork/extensions/pi/agentfork-guard.ts" "$HOME/.pi/agent/extensions/agentfork-guard.ts"
      run ln -sfn "$REPO_DIR/skills/agentfork" "$HOME/.pi/agent/skills/agentfork"
      ;;
    *)
      echo "Skipping unknown target: $t"
      ;;
  esac
done

echo "==> Done! Run 'agentfork audit' to verify."
