"""Unified configuration loader and profile presets for AgentFork."""

from __future__ import annotations

import json
import os
import re
from copy import deepcopy
from typing import Any

CONFIG_PATH = os.path.expanduser("~/.config/agentfork/config.json")
LEGACY_TOKEN_GUARD_CONFIG = os.path.expanduser("~/.config/token-guard/config.json")
STATE_DIR = os.path.expanduser("~/.local/state/agentfork")
LOCAL_CONFIG_RELPATH = os.path.join(".agentfork", "config.json")

PROFILES: dict[str, dict[str, Any]] = {
    "economy": {
        "description": "Maximum quota savings: lightweight models for scout/coder/verifier and automatic flash routing.",
        "auto_route_flash": True,
        "roles": {
            "brain": {"cli": "agy", "model": "pro"},
            "scout": {"cli": "agy", "model": "flash_lite"},
            "coder": {"cli": "agy", "model": "flash"},
            "verifier": {"cli": "agy", "model": "flash_lite"},
        },
    },
    "balanced": {
        "description": "Default balanced mode: flash for scout/verifier, flagship for brain/coder, auto-route lightweight subagents to flash.",
        "auto_route_flash": True,
        "roles": {
            "brain": {"cli": "agy", "model": "pro"},
            "scout": {"cli": "agy", "model": "flash"},
            "coder": {"cli": "codex", "model": ""},
            "verifier": {"cli": "agy", "model": "flash"},
        },
    },
    "quality": {
        "description": "Quota-rich quality-first mode: inherit/pro across all roles, disable automatic flash downgrade (keeps 1x built-in & <200k guards).",
        "auto_route_flash": False,
        "roles": {
            "brain": {"cli": "agy", "model": "pro"},
            "scout": {"cli": "agy", "model": "pro"},
            "coder": {"cli": "codex", "model": ""},
            "verifier": {"cli": "agy", "model": "pro"},
        },
    },
}

DEFAULT_PROFILE = "balanced"

DEFAULT_CONFIG: dict[str, Any] = {
    "enabled": True,
    "profile": DEFAULT_PROFILE,
    "targets": ["agy", "claude", "codex", "pi"],
    # Watchdog & alert thresholds
    "burn_10m_warning_m": 15.0,
    "burn_10m_critical_m": 25.0,
    "daily_warning_m": 200.0,
    "daily_critical_m": 400.0,
    "over200k_turns_warning": 20,
    "subagent_xhigh_turns_warning": 120,
    "poll_calls_30m_warning": 8,
    "data_read_file_30m_warning": 20,
    "read_file_30m_warning": 80,
    "cooldown_minutes": 60,
    # Runtime context-guard thresholds (in thousands of tokens)
    "context_guard_enabled": True,
    "context_guard_warn_k": 180,
    "context_guard_urgent_k": 260,
    "context_guard_reset_k": 140,
    # 4x custom-agent billing protection (agy >= 1.5.17)
    "block_4x_custom_agents": True,
    # Auto-route lightweight agy subagents (research / test / lint) from inherit -> flash
    "auto_route_flash": True,
    # Heterogeneous Brain / Worker routing table
    "roles": deepcopy(PROFILES[DEFAULT_PROFILE]["roles"]),
    # Optional notification binary (e.g. ~/.local/bin/notify)
    "notify_bin": os.path.expanduser("~/.local/bin/notify"),
}


def _apply_layer(cfg: dict[str, Any], layer: dict[str, Any]) -> None:
    """Merge a single config dict layer onto cfg, applying profile defaults before explicit overrides."""
    profile_name = layer.get("profile")
    if isinstance(profile_name, str) and profile_name in PROFILES:
        preset = PROFILES[profile_name]
        cfg["profile"] = profile_name
        cfg["auto_route_flash"] = preset["auto_route_flash"]
        cfg["roles"] = deepcopy(preset["roles"])

    for k, v in layer.items():
        if k == "profile":
            if isinstance(v, str) and v in PROFILES:
                cfg["profile"] = v
        elif k == "roles" and isinstance(v, dict):
            for role_name, role_spec in v.items():
                if isinstance(role_spec, dict):
                    cfg["roles"][role_name] = deepcopy(role_spec)
        else:
            cfg[k] = deepcopy(v)


def _find_local_config(work_dir: str | None) -> str | None:
    if not work_dir:
        return None
    candidate = os.path.join(os.path.abspath(work_dir), LOCAL_CONFIG_RELPATH)
    return candidate if os.path.isfile(candidate) else None


def load_config(path: str | None = None, work_dir: str | None = None) -> dict[str, Any]:
    cfg = deepcopy(DEFAULT_CONFIG)
    if path:
        candidates = [path]
    else:
        candidates = [LEGACY_TOKEN_GUARD_CONFIG, CONFIG_PATH]
        local_cfg = _find_local_config(work_dir or os.getcwd())
        if local_cfg:
            candidates.append(local_cfg)

    for p in candidates:
        if not p or not os.path.isfile(p):
            continue
        try:
            with open(p, "r", encoding="utf-8") as f:
                user_cfg = json.load(f)
            if isinstance(user_cfg, dict):
                _apply_layer(cfg, user_cfg)
        except Exception:
            continue
    return cfg


def render_rules_markdown(profile: str = DEFAULT_PROFILE) -> str:
    """Render the standing Brain/Worker rule block tailored to the active quota profile."""
    if profile not in PROFILES:
        profile = DEFAULT_PROFILE

    if profile == "quality":
        medium_line = (
            "   - **Medium** (feature/bugfix + tests, 3+ files, or moderate exploration): "
            "run **Scout (`inherit`/`pro` or `flash` for speed) → Implement (`inherit`/`pro`) → Verify (`inherit`/`pro` or `flash`)** "
            "so the main session stays lean without sacrificing quality."
        )
        tier_line = (
            "   - **Quality-First Profile (`quality`)**: Default to `inherit` / `pro` (`opus` / flagship) across implementation, "
            "debugging, architecture, and review; optionally use `flash` / `haiku` / `mini` only when you want faster mechanical scans or smoke checks."
        )
    elif profile == "economy":
        medium_line = (
            "   - **Medium** (feature/bugfix + tests, 3+ files, or moderate exploration): "
            "run **Scout (`flash_lite`/`haiku`) → Implement (`flash` for routine, `pro` for hard logic) → Verify (`flash_lite`/`haiku`)** "
            "to maximize quota savings."
        )
        tier_line = (
            "   - **Economy Profile (`economy`)**: Default to lightweight models (`flash` / `flash_lite` / `haiku` / `mini`) "
            "for scouting, routine edits, log summarization, linting, tests, and QA; reserve flagship models (`pro` / `opus`) strictly for hard debugging and core architecture."
        )
    else:
        medium_line = (
            "   - **Medium** (feature/bugfix + tests, 3+ files, or moderate exploration): "
            "run **Scout (fast/cheap model) → Implement (`inherit`/`pro`) → Verify (fast/cheap model)** so the main session stays lean."
        )
        tier_line = (
            "   - **Balanced Profile (`balanced`)**: Use lightweight models (`flash` / `haiku` / `mini`) for scouting, "
            "log summarization, linting, tests, and QA; use flagship models (`pro` / `inherit` / `opus`) for implementation, core algorithms, architecture, and hard debugging."
        )

    return (
        "# AgentFork: Auto-Triage & Brain/Worker Rules\n\n"
        f"<!-- profile: {profile} -->\n"
        "Apply these standing rules automatically on every task — no extra commands needed:\n\n"
        "1. **Auto-Triage Every Task (`Small / Medium / Large`)**\n"
        "   - **Small** (1–2 small files, quick lookup/edit, <10 turns): finish directly in the current session — do NOT spawn a subagent or fork (avoids ~25k cold-start overhead).\n"
        f"{medium_line}\n"
        "   - **Large** (>800-line giant files, multi-module refactor, heavy logs, or iterative test-fix loops): act as a lean Brain and split into short-lived workers (<180k each) or invoke `agentfork auto \"<task>\"` for isolated per-run handoffs and automatic retry.\n\n"
        "2. **Model Policy & 1× Standard Quota Only**\n"
        f"{tier_line}\n"
        "   - On Antigravity (`agy >= 1.5.17`), **always use built-in subagents (`research` / `self`) or headless `agy -p` without `--agent`**. Never use custom agents (`.agents/agents/*`, `~/.gemini/config/agents/*`, `define_subagent`, or `agy --agent <custom>`), which incur a 4× quota multiplier.\n\n"
        "3. **Scout-First on Large Files & Logs**\n"
        "   - Never loop `read_file` 20+ times on giant source files or raw logs.\n"
        "   - Locate exact symbol/line ranges first with `rg -n` (or a scout), and summarize large logs with a single concise script (<80 lines output).\n\n"
        "4. **180k Handoff & Context Hygiene**\n"
        "   - One milestone per worker; write detailed outputs to disk and return a <=10-line summary.\n"
        "   - Around 150–180k tokens (or on `[AgentFork Context Guard]` notice), finish the current atomic step, save a handoff, and return (workers) or remind the user to `/compact` (Brain).\n"
    )


def save_profile(
    profile: str,
    *,
    local: bool = False,
    work_dir: str = ".",
    config_path: str | None = None,
) -> tuple[str, dict[str, Any]]:
    """Persist a profile preset (and its default roles/auto_route_flash) to global or project-local config."""
    if profile not in PROFILES:
        raise ValueError(f"Unknown profile '{profile}'. Choose from: {', '.join(PROFILES)}")

    if config_path:
        target = os.path.expanduser(config_path)
    elif local:
        target = os.path.join(os.path.abspath(work_dir), LOCAL_CONFIG_RELPATH)
    else:
        target = CONFIG_PATH

    existing: dict[str, Any] = {}
    if os.path.isfile(target):
        try:
            with open(target, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                existing = loaded
        except Exception:
            existing = {}

    preset = PROFILES[profile]
    existing["profile"] = profile
    existing["auto_route_flash"] = preset["auto_route_flash"]
    existing["roles"] = deepcopy(preset["roles"])

    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(target, "w", encoding="utf-8") as f:
        json.dump(existing, f, ensure_ascii=False, indent=2)
        f.write("\n")
    return target, existing


def sync_rule_block_file(target_file: str, profile: str = DEFAULT_PROFILE) -> bool:
    """Update or append the managed <!-- AGENTFORK:START --> rule block in target_file."""
    body = render_rules_markdown(profile).strip()
    block = f"<!-- AGENTFORK:START -->\n{body}\n<!-- AGENTFORK:END -->"
    existing = ""
    if os.path.isfile(target_file):
        with open(target_file, "r", encoding="utf-8") as f:
            existing = f.read()

    if "<!-- AGENTFORK:START -->" in existing and "<!-- AGENTFORK:END -->" in existing:
        updated = re.sub(
            r"<!-- AGENTFORK:START -->.*?<!-- AGENTFORK:END -->",
            block,
            existing,
            flags=re.DOTALL,
        )
    elif existing.strip():
        updated = existing.rstrip() + "\n\n" + block + "\n"
    else:
        updated = block + "\n"

    os.makedirs(os.path.dirname(target_file), exist_ok=True)
    with open(target_file, "w", encoding="utf-8") as f:
        f.write(updated)
    return True


def sync_installed_rule_blocks(profile: str) -> list[str]:
    """Refresh any already-managed AgentFork rule blocks across installed CLI rule files."""
    candidates = [
        os.path.expanduser("~/.gemini/config/GEMINI.md"),
        os.path.expanduser("~/.claude/CLAUDE.md"),
        os.path.expanduser("~/.codex/AGENTS.md"),
        os.path.expanduser("~/.pi/agent/AGENTS.md"),
    ]
    synced: list[str] = []
    for path in candidates:
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8") as f:
                text = f.read()
        except Exception:
            continue
        if "<!-- AGENTFORK:START -->" in text and "<!-- AGENTFORK:END -->" in text:
            sync_rule_block_file(path, profile=profile)
            synced.append(path)
    return synced
