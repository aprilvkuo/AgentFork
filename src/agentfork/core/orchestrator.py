"""Heterogeneous Brain / Worker headless orchestrator across agy, claude, codex, and pi.

Supports:
- Per-run isolated handoff directories (`.agentfork/runs/<run_id>/handoffs/`)
  so stale handoffs from previous runs can never leak into a new run.
- `run_workflow`: DAG execution of explicit stages with dependency waves.
- `plan_from_goal`: invokes the configured `brain` CLI/model to decompose a
  natural-language goal into a structured multi-stage JSON plan.
- `run_goal`: autonomous end-to-end loop (Brain Plan -> Scout -> Coder ->
  Verifier, with automatic fresh-worker retry on verification failure).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from typing import Any, Callable

from agentfork.adapters import agy, claude, codex, pi
from agentfork.core.config import load_config
from agentfork.core.schema import WorkerResult, WorkerStage

CLI_DRIVERS: dict[str, Callable[..., list[str]]] = {
    "agy": agy.build_headless_command,
    "claude": claude.build_headless_command,
    "codex": codex.build_headless_command,
    "pi": pi.build_headless_command,
}

CommandRunner = Callable[[list[str], str, int], subprocess.CompletedProcess[str]]


def _default_runner(cmd: list[str], cwd: str, timeout_sec: int) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, cwd=cwd, text=True, capture_output=True, timeout=timeout_sec)


def new_run_id() -> str:
    ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    return f"{ts}-{uuid.uuid4().hex[:6]}"


def resolve_stage_route(stage: WorkerStage, cfg: dict[str, Any]) -> tuple[str, str]:
    roles = cfg.get("roles") or {}
    role_cfg = roles.get(stage.role) or {}
    cli = (stage.cli or role_cfg.get("cli") or "agy").strip().lower()
    model = (stage.model if stage.model != "" else str(role_cfg.get("model") or "")).strip()
    if cli not in CLI_DRIVERS:
        raise ValueError(f"Unsupported CLI backend: {cli!r}. Supported: {sorted(CLI_DRIVERS)}")
    return cli, model


def _build_worker_prompt(stage: WorkerStage, dep_handoffs: dict[str, str], handoff_path: str) -> str:
    parts = [
        f"[AgentFork Worker | stage={stage.name} | role={stage.role}]",
        "Operating Rules:",
        "- Focus strictly on this single milestone; keep context lean (<180k).",
        "- Use `rg -n` or concise scripts instead of repeated full-file reads.",
        f"- Write your structured handoff (files changed, exact line ranges, commands run, pass/fail result, remaining issues) to `{handoff_path}`.",
        "- Return a compact <=10-line final summary.",
    ]
    if dep_handoffs:
        parts.append("\nUpstream Handoffs:")
        for dep_name, text in dep_handoffs.items():
            snippet = text.strip()[:4000]
            parts.append(f"--- {dep_name} ---\n{snippet}")
    parts.append(f"\nTask:\n{stage.prompt}")
    return "\n".join(parts)


def run_stage(
    stage: WorkerStage,
    *,
    cfg: dict[str, Any],
    work_dir: str,
    dep_handoffs: dict[str, str],
    run_dir: str | None = None,
    dry_run: bool = False,
    runner: CommandRunner = _default_runner,
) -> WorkerResult:
    cli, model = resolve_stage_route(stage, cfg)
    handoff_dir = os.path.join(run_dir, "handoffs") if run_dir else os.path.join(work_dir, ".agentfork", "runs", new_run_id(), "handoffs")
    os.makedirs(handoff_dir, exist_ok=True)
    handoff_path = stage.handoff_out or os.path.join(handoff_dir, f"{stage.name}.md")

    # Never allow a pre-existing stale file at handoff_path to masquerade as this run's output
    if not dry_run and not stage.handoff_out and os.path.isfile(handoff_path):
        try:
            os.remove(handoff_path)
        except OSError:
            pass

    prompt = _build_worker_prompt(stage, dep_handoffs, handoff_path)
    cmd = CLI_DRIVERS[cli](prompt, model=model)
    cwd = stage.cwd or work_dir

    if dry_run:
        return WorkerResult(
            stage=stage.name,
            role=stage.role,
            cli=cli,
            model=model,
            returncode=0,
            duration_sec=0.0,
            stdout_tail=f"[dry-run] {' '.join(cmd[:4])} <prompt:{len(prompt)} chars>",
            stderr_tail="",
            handoff_path=handoff_path,
            command=cmd,
        )

    t0 = time.monotonic()
    res = runner(cmd, cwd, stage.timeout_sec)
    dur = round(time.monotonic() - t0, 2)

    # Validate handoff: if worker did not create a non-empty file, synthesize one from stdout/stderr
    has_valid_handoff = os.path.isfile(handoff_path) and os.path.getsize(handoff_path) > 0
    if not has_valid_handoff:
        fallback_body = (res.stdout or "").strip()[-8000:] or (res.stderr or "").strip()[-4000:]
        if fallback_body:
            with open(handoff_path, "w", encoding="utf-8") as f:
                f.write(f"<!-- synthesized from worker output (rc={res.returncode}) -->\n{fallback_body}\n")

    return WorkerResult(
        stage=stage.name,
        role=stage.role,
        cli=cli,
        model=model,
        returncode=res.returncode,
        duration_sec=dur,
        stdout_tail="\n".join((res.stdout or "").splitlines()[-25:]),
        stderr_tail="\n".join((res.stderr or "").splitlines()[-15:]),
        handoff_path=handoff_path,
        command=cmd,
    )


def load_workflow(path: str) -> list[WorkerStage]:
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    return parse_stages_data(data)


def parse_stages_data(data: Any) -> list[WorkerStage]:
    raw_stages = data.get("stages") if isinstance(data, dict) else data
    if not isinstance(raw_stages, list) or not raw_stages:
        raise ValueError("Workflow must contain a non-empty 'stages' list.")
    stages: list[WorkerStage] = []
    for item in raw_stages:
        stages.append(WorkerStage(
            name=str(item["name"]),
            role=str(item.get("role", "coder")),
            prompt=str(item["prompt"]),
            cli=str(item.get("cli", "")),
            model=str(item.get("model", "")),
            cwd=str(item.get("cwd", "")),
            timeout_sec=int(item.get("timeout_sec", 600)),
            handoff_out=str(item.get("handoff_out", "")),
            depends_on=list(item.get("depends_on") or []),
        ))
    return stages


def run_workflow(
    stages: list[WorkerStage],
    *,
    cfg: dict[str, Any] | None = None,
    work_dir: str = ".",
    max_workers: int = 4,
    dry_run: bool = False,
    run_id: str | None = None,
    runner: CommandRunner = _default_runner,
    stop_on_error: bool = True,
) -> list[WorkerResult]:
    """Execute a DAG of heterogeneous worker stages inside an isolated run directory."""
    cfg = cfg or load_config()
    work_dir = os.path.abspath(work_dir)
    rid = run_id or new_run_id()
    run_dir = os.path.join(work_dir, ".agentfork", "runs", rid)
    os.makedirs(os.path.join(run_dir, "handoffs"), exist_ok=True)

    pending = {s.name: s for s in stages}
    completed: dict[str, WorkerResult] = {}
    ordered_results: list[WorkerResult] = []

    while pending:
        ready = [s for s in pending.values() if all(dep in completed for dep in s.depends_on)]
        if not ready:
            missing = {s.name: [d for d in s.depends_on if d not in completed] for s in pending.values()}
            raise ValueError(f"Cycle or missing dependency in workflow stages: {missing}")

        with ThreadPoolExecutor(max_workers=min(max_workers, len(ready))) as pool:
            futs = {}
            for st in ready:
                dep_handoffs: dict[str, str] = {}
                for dep in st.depends_on:
                    hp = completed[dep].handoff_path
                    if hp and os.path.isfile(hp):
                        with open(hp, "r", encoding="utf-8", errors="ignore") as f:
                            dep_handoffs[dep] = f.read()
                futs[
                    pool.submit(
                        run_stage,
                        st,
                        cfg=cfg,
                        work_dir=work_dir,
                        dep_handoffs=dep_handoffs,
                        run_dir=run_dir,
                        dry_run=dry_run,
                        runner=runner,
                    )
                ] = st

            for fut in as_completed(futs):
                st = futs[fut]
                res = fut.result()
                completed[st.name] = res
                ordered_results.append(res)
                del pending[st.name]
                if res.returncode != 0 and not dry_run and stop_on_error:
                    raise RuntimeError(
                        f"Stage '{st.name}' ({res.cli}) failed with exit code {res.returncode}: {res.stderr_tail}"
                    )

    if not dry_run:
        with open(os.path.join(run_dir, "results.json"), "w", encoding="utf-8") as f:
            json.dump([r.to_dict() for r in ordered_results], f, ensure_ascii=False, indent=2)

    return ordered_results


def _extract_json_block(text: str) -> dict[str, Any]:
    """Extract a JSON object from raw model output (handles fenced ```json blocks)."""
    text = text.strip()
    # Try fenced code block first
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if m:
        return json.loads(m.group(1))
    # Fallback: outermost {...}
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        return json.loads(text[start : end + 1])
    raise ValueError("No JSON object found in Brain planner output.")


def default_goal_stages(goal: str, verify_cmd: str = "") -> list[WorkerStage]:
    """Deterministic fallback 3-stage plan (Scout -> Implement -> Verify)."""
    verify_prompt = (
        f"Run `{verify_cmd}` and verify the goal is completely met: {goal}. "
        "Exit with non-zero status if any test/check fails, and summarize exact failures."
        if verify_cmd
        else f"Run the project's test suite and linters to verify: {goal}. "
        "Exit with non-zero status if any check fails, and summarize exact failures."
    )
    return [
        WorkerStage(
            name="scout",
            role="scout",
            prompt=(
                f"Goal: {goal}\n"
                "Use `rg -n` and targeted reads to locate relevant files, entrypoints, tests, and exact line ranges. "
                "Do NOT edit any files."
            ),
        ),
        WorkerStage(
            name="implement",
            role="coder",
            depends_on=["scout"],
            prompt=(
                f"Goal: {goal}\n"
                "Using the scout handoff, implement the minimal, clean code changes needed to achieve the goal."
            ),
        ),
        WorkerStage(
            name="verify",
            role="verifier",
            depends_on=["implement"],
            prompt=verify_prompt,
        ),
    ]


def plan_from_goal(
    goal: str,
    *,
    cfg: dict[str, Any],
    work_dir: str,
    verify_cmd: str = "",
    dry_run: bool = False,
    runner: CommandRunner = _default_runner,
) -> list[WorkerStage]:
    """Invoke the configured `brain` role to decompose a goal into a JSON stage DAG."""
    if dry_run:
        return default_goal_stages(goal, verify_cmd=verify_cmd)

    brain_stage = WorkerStage(
        name="brain-plan",
        role="brain",
        prompt=(
            "You are the AgentFork Brain planner. Decompose the following goal into a lean 2–4 stage DAG "
            "using roles `scout`, `coder`, and `verifier`. Never put parallel `coder` stages on overlapping files.\n"
            "Output ONLY valid JSON matching:\n"
            '{"stages": [{"name": "scout", "role": "scout", "prompt": "...", "depends_on": []}, ...]}\n\n'
            f"Goal: {goal}\n"
            + (f"Required verification command: {verify_cmd}\n" if verify_cmd else "")
        ),
        timeout_sec=180,
    )
    cli, model = resolve_stage_route(brain_stage, cfg)
    cmd = CLI_DRIVERS[cli](brain_stage.prompt, model=model)
    try:
        res = runner(cmd, work_dir, brain_stage.timeout_sec)
        if res.returncode == 0 and res.stdout.strip():
            plan_obj = _extract_json_block(res.stdout)
            return parse_stages_data(plan_obj)
    except Exception:
        pass
    return default_goal_stages(goal, verify_cmd=verify_cmd)


def run_goal(
    goal: str,
    *,
    cfg: dict[str, Any] | None = None,
    work_dir: str = ".",
    verify_cmd: str = "",
    max_retries: int = 2,
    use_brain_planner: bool = True,
    max_workers: int = 4,
    dry_run: bool = False,
    runner: CommandRunner = _default_runner,
) -> dict[str, Any]:
    """Autonomous end-to-end Brain/Worker loop with automatic verify -> fix retries."""
    cfg = cfg or load_config()
    work_dir = os.path.abspath(work_dir)
    rid = new_run_id()
    run_dir = os.path.join(work_dir, ".agentfork", "runs", rid)
    os.makedirs(os.path.join(run_dir, "handoffs"), exist_ok=True)

    stages = (
        plan_from_goal(goal, cfg=cfg, work_dir=work_dir, verify_cmd=verify_cmd, dry_run=dry_run, runner=runner)
        if use_brain_planner
        else default_goal_stages(goal, verify_cmd=verify_cmd)
    )

    if not dry_run:
        with open(os.path.join(run_dir, "plan.json"), "w", encoding="utf-8") as f:
            json.dump({"goal": goal, "stages": [s.__dict__ for s in stages]}, f, ensure_ascii=False, indent=2)

    all_results = run_workflow(
        stages,
        cfg=cfg,
        work_dir=work_dir,
        max_workers=max_workers,
        dry_run=dry_run,
        run_id=rid,
        runner=runner,
        stop_on_error=False,
    )

    # Automatic fresh-worker fix -> verify retry loop if the final stage failed
    retries_used = 0
    while not dry_run and all_results and all_results[-1].returncode != 0 and retries_used < max_retries:
        retries_used += 1
        failed = all_results[-1]
        fail_context = ""
        if failed.handoff_path and os.path.isfile(failed.handoff_path):
            with open(failed.handoff_path, "r", encoding="utf-8", errors="ignore") as f:
                fail_context = f.read()
        if not fail_context:
            fail_context = f"stdout:\n{failed.stdout_tail}\nstderr:\n{failed.stderr_tail}"

        fix_stage = WorkerStage(
            name=f"fix-retry-{retries_used}",
            role="coder",
            prompt=(
                f"Goal: {goal}\n"
                f"Previous verification stage `{failed.stage}` failed (rc={failed.returncode}). "
                "Fix the root cause cleanly without breaking passing tests."
            ),
        )
        fix_res = run_stage(
            fix_stage,
            cfg=cfg,
            work_dir=work_dir,
            dep_handoffs={failed.stage: fail_context},
            run_dir=run_dir,
            dry_run=dry_run,
            runner=runner,
        )
        all_results.append(fix_res)

        reverify_stage = WorkerStage(
            name=f"verify-retry-{retries_used}",
            role="verifier",
            prompt=(
                f"Re-verify goal after fix attempt #{retries_used}: {goal}\n"
                + (f"Run `{verify_cmd}` and report exact pass/fail results." if verify_cmd else "Run tests/linters and report exact pass/fail results.")
            ),
        )
        fix_handoff = ""
        if fix_res.handoff_path and os.path.isfile(fix_res.handoff_path):
            with open(fix_res.handoff_path, "r", encoding="utf-8", errors="ignore") as f:
                fix_handoff = f.read()
        ver_res = run_stage(
            reverify_stage,
            cfg=cfg,
            work_dir=work_dir,
            dep_handoffs={fix_stage.name: fix_handoff},
            run_dir=run_dir,
            dry_run=dry_run,
            runner=runner,
        )
        all_results.append(ver_res)

    succeeded = dry_run or (bool(all_results) and all_results[-1].returncode == 0)
    summary = {
        "run_id": rid,
        "run_dir": run_dir,
        "goal": goal,
        "succeeded": succeeded,
        "retries_used": retries_used,
        "results": [r.to_dict() for r in all_results],
    }
    if not dry_run:
        with open(os.path.join(run_dir, "summary.json"), "w", encoding="utf-8") as f:
            json.dump(summary, f, ensure_ascii=False, indent=2)
    return summary
