# AgentFork: Brain / Worker Separation Rules

Follow these standing rules across `agy`, `claude`, `codex`, and `pi` to keep every session lean (<200k tokens), modular, and on 1× standard quota:

1. **Lean Brain, Short-Lived Workers**
   - For multi-step engineering tasks, giant-file edits (>800 lines), broad codebase/log exploration, or long test/debug loops, act as a **lean Brain** and fork discrete milestones to short-lived Workers.
   - Keep trivial 1–2 step lookups/edits directly in the Brain to avoid ~25k worker startup overhead.

2. **Model-Tiered & 1× Standard Quota Only**
   - Match model tier to task difficulty: lightweight models (`flash` / `haiku` / `mini`) for scouting, log summarization, linting, tests, and QA; flagship models (`pro` / `opus` / `codex`) strictly for core algorithms, architecture, and hard debugging.
   - On Antigravity (`agy >= 1.5.17`), **always use built-in subagents (`research` / `self`) or headless `agy -p` without `--agent`**. Never use custom agents (`.agents/agents/*`, `~/.gemini/config/agents/*`, `define_subagent`, or `agy --agent <custom>`), which trigger a 4× quota multiplier.

3. **Scout-First on Large Files & Logs**
   - Never loop `read_file` 20+ times on giant source files or raw logs.
   - Map exact symbol/line ranges first (via `rg -n` or a fast scout worker) and aggregate large logs with a concise script (<80 lines output).

4. **180k Handoff & Context Hygiene**
   - Give every worker 1 concrete milestone and an explicit exit condition. Write detailed outputs to disk and return a <=10-line summary to the Brain.
   - When context nears 150–180k (or on `[AgentFork Context Guard]` notice), finish the current atomic step, save a handoff, and return (workers) or remind the user to `/compact` (Brain).

5. **Reactive Wakeup (No Polling Loops)**
   - Never poll background tasks or subagents with `sleep` loops or repeated status checks. Wait for completion callbacks.
