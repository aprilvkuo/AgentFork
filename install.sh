#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TARGETS="agy,claude,codex,pi"
PROFILE=""
DRY_RUN=0
WIRE_HOOKS=0
WIRE_RULES=0
ENABLE_TIMER=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --targets) TARGETS="$2"; shift 2 ;;
    --profile) PROFILE="$2"; shift 2 ;;
    --wire-hooks) WIRE_HOOKS=1; shift ;;
    --wire-rules) WIRE_RULES=1; shift ;;
    --full) WIRE_HOOKS=1; WIRE_RULES=1; shift ;;
    --enable-timer) ENABLE_TIMER=1; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help)
      echo "Usage: ./install.sh [--targets agy,claude,codex,pi] [--profile economy|balanced|quality] [--full] [--wire-hooks] [--wire-rules] [--enable-timer] [--dry-run]"
      exit 0
      ;;
    *) echo "Unknown arg: $1" >&2; exit 1 ;;
  esac
done

if [[ -n "$PROFILE" && "$PROFILE" != "economy" && "$PROFILE" != "balanced" && "$PROFILE" != "quality" ]]; then
  echo "Invalid --profile: $PROFILE (expected: economy | balanced | quality)" >&2
  exit 1
fi

run() {
  if [[ "$DRY_RUN" -eq 1 ]]; then
    echo "[dry-run] $*"
  else
    "$@"
  fi
}

sync_rule_block() {
  local target_file="$1"
  local effective_profile="${PROFILE:-balanced}"
  if [[ "$DRY_RUN" -eq 1 ]]; then
    echo "[dry-run] sync AgentFork rule block (profile=$effective_profile) -> $target_file"
    return
  fi
  PYTHONPATH="$REPO_DIR/src${PYTHONPATH:+:$PYTHONPATH}" python3 - "$target_file" "$effective_profile" <<'PY'
import sys
from agentfork.core.config import sync_rule_block_file
target, profile = sys.argv[1], sys.argv[2]
sync_rule_block_file(target, profile=profile)
print(f"    Synced always-on rule block (profile={profile}) in {target}")
PY
}

wire_agy_hooks() {
  python3 - "$HOME/.gemini/config/hooks.json" <<'PY'
import json, os, sys
path = sys.argv[1]
os.makedirs(os.path.dirname(path), exist_ok=True)
data = {}
if os.path.isfile(path):
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
data["subagent-model-router"] = {
    "enabled": True,
    "PreToolUse": [{
        "matcher": "invoke_subagent|define_subagent|run_command",
        "hooks": [{"type": "command", "command": "~/.local/bin/agentfork hook agy pre-tool-use", "timeout": 5}],
    }],
}
data["context-guard"] = {
    "enabled": True,
    "PostInvocation": [
        {"type": "command", "command": "~/.local/bin/agentfork hook agy post-invocation", "timeout": 5}
    ],
}
with open(path, "w", encoding="utf-8") as f:
    json.dump(data, f, ensure_ascii=False, indent=2)
print(f"    Wired agy hooks in {path}")
PY
}

wire_claude_hooks() {
  python3 - "$HOME/.claude/settings.json" <<'PY'
import json, os, sys
path = sys.argv[1]
os.makedirs(os.path.dirname(path), exist_ok=True)
data = {}
if os.path.isfile(path):
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
hooks = data.setdefault("hooks", {})
stop_list = hooks.setdefault("Stop", [])
cmd = os.path.expanduser("~/.local/bin/agentfork") + " hook claude stop"
already = any(
    isinstance(entry, dict) and any(h.get("command") == cmd for h in (entry.get("hooks") or []) if isinstance(h, dict))
    for entry in stop_list
)
if not already:
    stop_list.append({"hooks": [{"type": "command", "command": cmd, "timeout": 5}]})
with open(path, "w", encoding="utf-8") as f:
    json.dump(data, f, ensure_ascii=False, indent=2)
print(f"    Wired claude Stop hook in {path}")
PY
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

if [[ -n "$PROFILE" ]]; then
  echo "==> Applying quota/model profile: $PROFILE"
  if [[ "$DRY_RUN" -eq 1 ]]; then
    echo "[dry-run] agentfork profile set $PROFILE --no-sync-rules"
  else
    PYTHONPATH="$REPO_DIR/src${PYTHONPATH:+:$PYTHONPATH}" python3 -m agentfork.cli profile set "$PROFILE" --no-sync-rules
  fi
fi

IFS=',' read -ra TARGET_ARR <<< "$TARGETS"
for t in "${TARGET_ARR[@]}"; do
  case "$t" in
    agy)
      echo "==> Configuring agy"
      run mkdir -p "$HOME/.agents/skills"
      run ln -sfn "$REPO_DIR/skills/agentfork" "$HOME/.agents/skills/agentfork"
      if [[ "$WIRE_HOOKS" -eq 1 && "$DRY_RUN" -eq 0 ]]; then
        wire_agy_hooks
      elif [[ "$WIRE_HOOKS" -eq 1 ]]; then
        echo "[dry-run] wire agy hooks in ~/.gemini/config/hooks.json"
      fi
      if [[ "$WIRE_RULES" -eq 1 ]]; then
        # Only append if user's GEMINI.md doesn't already include Auto-Triage rules
        if ! grep -q "Auto-Triage" "$HOME/.gemini/config/GEMINI.md" 2>/dev/null; then
          sync_rule_block "$HOME/.gemini/config/GEMINI.md"
        else
          echo "    ~/.gemini/config/GEMINI.md already contains Auto-Triage rules (kept intact)"
        fi
      fi
      ;;
    claude)
      echo "==> Configuring claude"
      run mkdir -p "$HOME/.claude/skills"
      run ln -sfn "$REPO_DIR/skills/agentfork" "$HOME/.claude/skills/agentfork"
      if [[ "$WIRE_HOOKS" -eq 1 && "$DRY_RUN" -eq 0 ]]; then
        wire_claude_hooks
      elif [[ "$WIRE_HOOKS" -eq 1 ]]; then
        echo "[dry-run] wire claude Stop hook in ~/.claude/settings.json"
      fi
      if [[ "$WIRE_RULES" -eq 1 ]]; then
        sync_rule_block "$HOME/.claude/CLAUDE.md"
      fi
      ;;
    codex)
      echo "==> Configuring codex"
      run mkdir -p "$HOME/.agents/skills"
      run ln -sfn "$REPO_DIR/skills/agentfork" "$HOME/.agents/skills/agentfork"
      if [[ "$WIRE_RULES" -eq 1 ]]; then
        sync_rule_block "$HOME/.codex/AGENTS.md"
      fi
      ;;
    pi)
      echo "==> Configuring pi"
      run mkdir -p "$HOME/.pi/agent/extensions" "$HOME/.pi/agent/skills"
      run ln -sfn "$REPO_DIR/src/agentfork/extensions/pi/agentfork-guard.ts" "$HOME/.pi/agent/extensions/agentfork-guard.ts"
      run ln -sfn "$REPO_DIR/skills/agentfork" "$HOME/.pi/agent/skills/agentfork"
      if [[ "$WIRE_RULES" -eq 1 ]]; then
        sync_rule_block "$HOME/.pi/agent/AGENTS.md"
      fi
      ;;
    *)
      echo "Skipping unknown target: $t"
      ;;
  esac
done

if [[ "$ENABLE_TIMER" -eq 1 ]]; then
  echo "==> Installing systemd user watchdog timer (agentfork-watch.timer)"
  run mkdir -p "$HOME/.config/systemd/user"
  run cp "$REPO_DIR/systemd/agentfork-watch.service" "$HOME/.config/systemd/user/"
  run cp "$REPO_DIR/systemd/agentfork-watch.timer" "$HOME/.config/systemd/user/"
  run systemctl --user daemon-reload
  run systemctl --user enable --now agentfork-watch.timer
fi

echo "==> Done! Always-on rules and hooks are active in all newly started CLI sessions."
