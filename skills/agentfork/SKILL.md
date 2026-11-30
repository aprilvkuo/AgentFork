---
name: agentfork
description: >-
  Apply the AgentFork Brain/Worker separation paradigm across agy, claude, codex,
  and pi: fork short-lived, model-tiered workers (in-session built-ins or headless
  CLI pipelines), keep every context under 200k at 1x standard quota, and run
  cross-CLI token/context audits.
---

# AgentFork Skill

Use **AgentFork** whenever a task is large enough to risk context bloat (>180k),
involves giant files (>800 lines), benefits from heterogeneous model/CLI routing,
or when auditing cross-CLI token consumption.

## 1. Cross-CLI Audit & Watchdog (Zero LLM Tokens)

```bash
agentfork audit                     # Audit agy + claude + codex + pi today
agentfork audit --targets agy,codex # Filter specific CLIs
agentfork watch --dry-run           # Preview watchdog alerts
```

## 2. Autonomous Goal Loop (`agentfork goal`)

Let the Brain plan, dispatch heterogeneous workers (`scout -> coder -> verifier`),
isolate handoffs per run (`.agentfork/runs/<run_id>/`), and automatically retry
fresh `coder -> verifier` workers on test failure:

```bash
agentfork goal "Refactor auth middleware and add unit tests" --verify "pytest -q" --max-retries 2
agentfork goal "Fix pagination bug" --cwd /path/to/repo --dry-run
```

## 3. Single Worker & Explicit DAG (`agentfork fork` / `agentfork run`)

Fork a single short-lived worker using role routing from `~/.config/agentfork/config.json`:

```bash
agentfork fork --role scout "Map symbol line ranges in scripts/team_runner.py"
agentfork fork --role coder --cli codex "Implement the refactor using .agentfork/handoffs/scout.md"
agentfork fork --role verifier --cli agy --model flash "Run pytest and summarize failures"
```

Or run a multi-stage DAG workflow (`Scout -> Coder -> Verifier`) with automatic disk handoffs:

```bash
agentfork run workflow.json --cwd /path/to/repo
agentfork run workflow.json --dry-run
```

## 3. In-Session Brain / Worker Pattern

- **Scout** (`research` / `flash`): locate exact `file:start-end` ranges and call sites.
- **Implement** (`self` / `pro` or `flash`): apply focused edits for 1 milestone using the scout's ranges.
- **Verify** (`self` / `flash`): run tests/linters and return pass/fail counts + minimal root-cause snippets.
- **Hard Guardrails**: never invoke custom agents (`--agent <custom>`, `define_subagent`) on `agy >= 1.5.17`; hand off at 180k.
