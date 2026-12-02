# AgentFork

**English** | [简体中文](README_CN.md)

**Fork short-lived, model-tiered workers from a lean Brain across `agy`, `claude`, `codex`, and `pi` — stay under 200k context and at 1× standard quota.**

---

## Why AgentFork?

Long-running coding agent sessions suffer from two compounding problems:
1. **Context bloat (>200k tier)**: Reading giant files, dumping raw logs, and running 30-turn edit/test loops in one session pushes context to 300k–450k+, multiplying token burn and degrading reasoning quality.
2. **Custom-agent quota traps**: In Antigravity CLI (`agy >= 1.5.17`), custom agents (`.agents/agents/*`, `--agent <custom>`, `define_subagent`) are billed at **4× Gemini quota** compared to built-in/default agents.

**AgentFork** turns the Unix `fork()` model into a practical multi-CLI workflow paradigm:
- **Brain (Coordinator)**: Stays lean (<100k–180k), decomposes goals, routes tasks, and reviews compact handoffs.
- **Workers (Ephemeral Executors)**: Forked per milestone with **role-based model & CLI routing** (e.g. `scout -> agy:flash`, `coder -> codex`, `verifier -> agy:flash` or `claude:haiku`), writing structured handoffs to disk and exiting cleanly.
- **Zero-Token Runtime Guardrails**:
  - **180k / 260k Context Guard** (inline zero-token `/compact` reminder for Brain; automatic handoff instruction for subagents; auto-resets after `/compact`).
  - **4× Custom-Agent Blocker** (`PreToolUse` guard for `agy`).
  - **Cross-CLI Auditor & Watchdog** (`agy`, `claude`, `codex`, `pi`) with log-vs-code `read_file` separation and cooldown deduplication.

---

## Quick Start

Zero third-party Python dependencies (Python 3.10+ stdlib only):

```bash
cd ~/Projects/AgentFork
chmod +x install.sh
./install.sh --targets agy,claude,codex,pi --full
```

`--full` (`--wire-hooks --wire-rules`) installs the CLI, links skills, wires native hooks/extensions, and syncs the always-on `Small / Medium / Large` auto-triage rule block into `agy`, `claude`, `codex`, and `pi` — so it works automatically in normal sessions with no extra commands. Add `--enable-timer` if you also want the 5-minute zero-token `systemd --user` watchdog.

### 1. Auto-Triage by Task Size (`agentfork auto` — Recommended Default)

Zero-token (<5ms) local triage scores prompt scope, referenced file sizes (>800 lines), and verification needs, then routes automatically:
- **Small** → single direct worker (no unnecessary multi-stage cold-start overhead)
- **Medium** → deterministic `Scout (flash) -> Coder -> Verifier (flash)` + auto-retry (skips extra Brain planning turn)
- **Large** → full Brain-planned heterogeneous DAG + per-run isolation + auto-retry

```bash
agentfork auto "Fix typo in README.md" --dry-run
agentfork auto "Fix pagination bug and add unit test" --verify "pytest -q" --dry-run
agentfork auto "Refactor team_runner_v5.py into modular components" --verify "pytest -q"
```

### 2. Explicit Autonomous Goal Loop (`agentfork goal`)

Describe a high-level objective once — AgentFork invokes your configured **Brain** to plan stages, dispatches heterogeneous short-lived workers (`scout -> coder -> verifier`) inside an isolated `.agentfork/runs/<run_id>/` directory, and automatically retries fresh `coder -> verifier` workers if verification fails:

```bash
agentfork goal "Refactor auth middleware and add unit tests" --verify "pytest -q" --max-retries 2
agentfork goal "Fix pagination bug" --cwd /path/to/repo --dry-run
```

### 2. Cross-CLI Audit & Watchdog

```bash
agentfork audit                       # Markdown report across agy, claude, codex, pi
agentfork audit --targets agy,codex   # Filter specific CLIs
agentfork audit --json                # Machine-readable JSON
agentfork watch --dry-run             # Preview zero-token watchdog alerts
```

### 2. Fork a Single Role-Routed Worker

Configure role routing in `~/.config/agentfork/config.json`:

```json
"roles": {
  "brain":    { "cli": "agy",   "model": "pro" },
  "scout":    { "cli": "agy",   "model": "flash" },
  "coder":    { "cli": "codex", "model": "" },
  "verifier": { "cli": "agy",   "model": "flash" }
}
```

Then fork workers from any shell or Brain session:

```bash
agentfork fork --role scout "Map symbol line ranges in scripts/runner.py"
agentfork fork --role coder --cli codex "Implement feature X using .agentfork/handoffs/scout.md"
agentfork fork --role verifier "Run pytest and summarize failures"
```

### 3. Run a Heterogeneous Multi-Stage DAG (`Scout -> Coder -> Verifier`)

```bash
agentfork run config/workflow.example.json --cwd /path/to/repo --dry-run
agentfork run config/workflow.example.json --cwd /path/to/repo
```

### 4. Switch Quota / Model Tiering Profiles (`economy` / `balanced` / `quality`)

AgentFork ships with three built-in profiles and supports project-local overrides (`.agentfork/config.json` overrides `~/.config/agentfork/config.json`):

| Profile | `auto_route_flash` (AGY hook) | Default Role Models (`brain` / `scout` / `coder` / `verifier`) | Best For |
|---|---|---|---|
| `economy` | `true` | `pro` / `flash_lite` / `flash` / `flash_lite` | Maximum quota savings |
| `balanced` *(default)* | `true` | `pro` / `flash` / `codex` / `flash` | Fast scouts + flagship implementation |
| `quality` | `false` | `pro` / `pro` / `codex` / `pro` | Abundant quota; never downgrades subagents to `flash` (keeps 1× built-in & <200k guards) |

```bash
agentfork profile show                       # inspect active profile & resolved roles
agentfork profile list                       # list built-in presets
agentfork profile set quality                # switch globally & sync managed CLI rule blocks
agentfork profile set quality --local        # override for current repo only (.agentfork/config.json)
./install.sh --full --profile quality        # install directly with a chosen profile
```

---

## Architecture

```text
AgentFork/
├── src/agentfork/
│   ├── cli.py                       # Unified CLI: audit | watch | hook | fork | run
│   ├── core/
│   │   ├── config.py                # Unified config + role routing table
│   │   ├── schema.py                # SessionRecord, Alert, WorkerStage, WorkerResult
│   │   ├── auditor.py               # Cross-CLI aggregator, alert rules & watchdog
│   │   ├── context_guard.py         # 180k/260k state machine with /compact reset
│   │   └── orchestrator.py          # Heterogeneous DAG worker runner + disk handoffs
│   ├── adapters/
│   │   ├── agy.py                   # AGY parser + 4x blocker + flash router + 180k guard + agy -p
│   │   ├── claude.py                # Claude parser + hooks + claude -p
│   │   ├── codex.py                 # Codex parser + codex exec
│   │   └── pi.py                    # Pi parser + pi -p
│   └── extensions/pi/
│       └── agentfork-guard.ts       # Pi native turn_end 180k/260k extension
├── rules/brain-worker.md            # Universal Brain/Worker rules (SSOT)
├── skills/agentfork/SKILL.md        # AgentFork orchestration & audit skill
├── config/                          # Example config & DAG workflow
├── systemd/                         # Optional 5-min watchdog timer
└── tests/                           # pytest suite
```

## Running Tests

```bash
pytest -q
```
