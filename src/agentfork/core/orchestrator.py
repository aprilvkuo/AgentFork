"""Heterogeneous Brain / Worker headless orchestrator across agy, claude, codex, and pi."""

from __future__ import annotations

import json
import os
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

from agentfork.adapters import agy, claude, codex, pi
from agentfork.core.config import load_config
from agentfork.core.schema import WorkerResult, WorkerStage

CLI_DRIVERS = {
    "agy": agy.build_headless_command,
    "claude": claude.build_headless_command,
    "codex": codex.build_headless_command,
    "pi": pi.build_headless_command,
}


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
        f"- Write your structured handoff summary (files changed, key findings, verification, next steps) to `{handoff_path}`.",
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
    dry_run: bool = False,
) -> WorkerResult:
    cli, model = resolve_stage_route(stage, cfg)
    handoff_dir = os.path.join(work_dir, ".agentfork", "handoffs")
    os.makedirs(handoff_dir, exist_ok=True)
    handoff_path = stage.handoff_out or os.path.join(handoff_dir, f"{stage.name}.md")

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
    res = subprocess.run(
        cmd,
        cwd=cwd,
        text=True,
        capture_output=True,
        timeout=stage.timeout_sec,
    )
    dur = round(time.monotonic() - t0, 2)

    # Ensure handoff file exists even if the worker only wrote to stdout
    if not os.path.isfile(handoff_path) and res.stdout.strip():
        with open(handoff_path, "w", encoding="utf-8") as f:
            f.write(res.stdout.strip()[-8000:] + "\n")

    return WorkerResult(
        stage=stage.name,
        role=stage.role,
        cli=cli,
        model=model,
        returncode=res.returncode,
        duration_sec=dur,
        stdout_tail="\n".join(res.stdout.splitlines()[-25:]),
        stderr_tail="\n".join(res.stderr.splitlines()[-15:]),
        handoff_path=handoff_path,
        command=cmd,
    )


def load_workflow(path: str) -> list[WorkerStage]:
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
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
) -> list[WorkerResult]:
    """Execute a DAG of heterogeneous worker stages, passing disk handoffs downstream."""
    cfg = cfg or load_config()
    work_dir = os.path.abspath(work_dir)
    pending = {s.name: s for s in stages}
    completed: dict[str, WorkerResult] = {}
    ordered_results: list[WorkerResult] = []

    while pending:
        ready = [
            s for s in pending.values()
            if all(dep in completed for dep in s.depends_on)
        ]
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
                futs[pool.submit(run_stage, st, cfg=cfg, work_dir=work_dir, dep_handoffs=dep_handoffs, dry_run=dry_run)] = st

            for fut in as_completed(futs):
                st = futs[fut]
                res = fut.result()
                completed[st.name] = res
                ordered_results.append(res)
                del pending[st.name]
                if res.returncode != 0 and not dry_run:
                    raise RuntimeError(
                        f"Stage '{st.name}' ({res.cli}) failed with exit code {res.returncode}: {res.stderr_tail}"
                    )

    return ordered_results
