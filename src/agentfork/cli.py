"""Unified CLI entry point for AgentFork."""

from __future__ import annotations

import argparse
import json
import sys

from agentfork import __version__
from agentfork.adapters import agy, claude
from agentfork.core.auditor import collect_diagnostics, evaluate_alerts, render_markdown_report, run_watch
from agentfork.core.config import load_config
from agentfork.core.orchestrator import load_workflow, run_goal, run_stage, run_workflow
from agentfork.core.schema import WorkerStage
from agentfork.core.triage import triage_task


def _cmd_audit(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    targets = [t.strip() for t in args.targets.split(",") if t.strip()] if args.targets else None
    diag = collect_diagnostics(cfg, targets=targets)
    alerts = evaluate_alerts(diag, cfg)
    if args.json:
        print(json.dumps({"diagnostics": diag, "alerts": alerts}, ensure_ascii=False, indent=2))
    else:
        print(render_markdown_report(diag, alerts))
    return 0


def _cmd_watch(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    targets = [t.strip() for t in args.targets.split(",") if t.strip()] if args.targets else None
    return run_watch(cfg, dry_run=args.dry_run, targets=targets)


def _cmd_hook(args: argparse.Namespace) -> int:
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
        if not isinstance(payload, dict):
            payload = {}
        cfg = load_config(args.config)
        if args.provider == "agy" and args.event == "pre-tool-use":
            out = agy.handle_pre_tool_use(payload, cfg)
        elif args.provider == "agy" and args.event == "post-invocation":
            out = agy.handle_post_invocation(payload, cfg)
        elif args.provider == "claude" and args.event in ("post-tool-use", "stop"):
            out = claude.handle_claude_hook(payload, cfg)
        else:
            out = {}
        sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
    except Exception:
        # Fail-open so hooks never crash an active coding session
        fallback = {"decision": "allow"} if args.event == "pre-tool-use" else {}
        sys.stdout.write(json.dumps(fallback) + "\n")
    return 0


def _cmd_fork(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    stage = WorkerStage(
        name=args.name or args.role,
        role=args.role,
        prompt=args.prompt,
        cli=args.cli or "",
        model=args.model or "",
        cwd=args.cwd or "",
        timeout_sec=args.timeout,
        handoff_out=args.handoff or "",
    )
    res = run_stage(stage, cfg=cfg, work_dir=args.cwd or ".", dep_handoffs={}, dry_run=args.dry_run)
    if args.json:
        print(json.dumps(res.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(f"[{res.stage}] cli={res.cli} model={res.model or 'default'} rc={res.returncode} ({res.duration_sec}s)")
        print(f"handoff: {res.handoff_path}")
        if res.stdout_tail:
            print(res.stdout_tail)
    return res.returncode


def _cmd_run(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    stages = load_workflow(args.workflow)
    results = run_workflow(
        stages,
        cfg=cfg,
        work_dir=args.cwd or ".",
        max_workers=args.max_workers,
        dry_run=args.dry_run,
    )
    if args.json:
        print(json.dumps([r.to_dict() for r in results], ensure_ascii=False, indent=2))
    else:
        for r in results:
            print(f"- [{r.stage}] role={r.role} cli={r.cli} model={r.model or 'default'} rc={r.returncode} ({r.duration_sec}s) -> {r.handoff_path}")
    return 0


def _cmd_goal(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    summary = run_goal(
        args.objective,
        cfg=cfg,
        work_dir=args.cwd or ".",
        verify_cmd=args.verify or "",
        max_retries=args.max_retries,
        use_brain_planner=not args.no_brain_plan,
        max_workers=args.max_workers,
        dry_run=args.dry_run,
    )
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        status = "OK" if summary["succeeded"] else "FAILED"
        print(f"AgentFork Goal [{status}] run_id={summary['run_id']} retries={summary['retries_used']}")
        print(f"Run dir: {summary['run_dir']}")
        for r in summary["results"]:
            print(f"- [{r['stage']}] role={r['role']} cli={r['cli']} model={r['model'] or 'default'} rc={r['returncode']} ({r['duration_sec']}s) -> {r['handoff_path']}")
    return 0 if summary["succeeded"] else 1


def _cmd_auto(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    work_dir = args.cwd or "."
    decision = triage_task(args.task, work_dir=work_dir, verify_cmd=args.verify or "")

    if decision.tier == "small":
        role = "scout" if decision.readonly else "coder"
        stage = WorkerStage(name=f"direct-{role}", role=role, prompt=args.task, cwd=work_dir)
        res = run_stage(stage, cfg=cfg, work_dir=work_dir, dep_handoffs={}, dry_run=args.dry_run)
        out = {"triage": decision.to_dict(), "mode": "direct", "succeeded": res.returncode == 0, "results": [res.to_dict()]}
    elif decision.tier == "medium":
        summary = run_goal(
            args.task,
            cfg=cfg,
            work_dir=work_dir,
            verify_cmd=args.verify or "",
            max_retries=args.max_retries,
            use_brain_planner=False,
            max_workers=args.max_workers,
            dry_run=args.dry_run,
        )
        out = {"triage": decision.to_dict(), "mode": "fast-3stage", **summary}
    else:
        summary = run_goal(
            args.task,
            cfg=cfg,
            work_dir=work_dir,
            verify_cmd=args.verify or "",
            max_retries=args.max_retries,
            use_brain_planner=True,
            max_workers=args.max_workers,
            dry_run=args.dry_run,
        )
        out = {"triage": decision.to_dict(), "mode": "brain-dag", **summary}

    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        print(f"AgentFork Auto Triage: tier={decision.tier.upper()} strategy={decision.strategy} (score={decision.score})")
        print(f"Reasons: {'; '.join(decision.reasons)}")
        for r in out["results"]:
            print(f"- [{r['stage']}] role={r['role']} cli={r['cli']} model={r['model'] or 'default'} rc={r['returncode']} ({r['duration_sec']}s) -> {r['handoff_path']}")
    return 0 if out["succeeded"] else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="agentfork",
        description="AgentFork: Brain/Worker separation paradigm across agy, claude, codex, and pi.",
    )
    parser.add_argument("--version", action="version", version=f"agentfork {__version__}")
    parser.add_argument("--config", help="Path to custom agentfork config.json")
    sub = parser.add_subparsers(dest="command", required=True)

    p_audit = sub.add_parser("audit", help="Print cross-CLI token & context audit report.")
    p_audit.add_argument("--targets", help="Comma-separated CLIs (default: agy,claude,codex,pi)")
    p_audit.add_argument("--json", action="store_true", help="Output JSON instead of Markdown")
    p_audit.set_defaults(func=_cmd_audit)

    p_watch = sub.add_parser("watch", help="Run zero-token watchdog and send alerts on anomaly.")
    p_watch.add_argument("--targets", help="Comma-separated CLIs (default: agy,claude,codex,pi)")
    p_watch.add_argument("--dry-run", action="store_true", help="Preview alert without sending")
    p_watch.set_defaults(func=_cmd_watch)

    p_hook = sub.add_parser("hook", help="Lifecycle hook entry point for native CLIs.")
    p_hook.add_argument("provider", choices=["agy", "claude"])
    p_hook.add_argument("event", choices=["pre-tool-use", "post-invocation", "post-tool-use", "stop"])
    p_hook.set_defaults(func=_cmd_hook)

    p_fork = sub.add_parser("fork", help="Fork a single short-lived worker using role routing.")
    p_fork.add_argument("prompt", help="Task prompt for the forked worker")
    p_fork.add_argument("--role", default="coder", help="Role key from config.roles (brain|scout|coder|verifier)")
    p_fork.add_argument("--name", help="Stage/handoff name")
    p_fork.add_argument("--cli", choices=["agy", "claude", "codex", "pi"], help="Override CLI backend")
    p_fork.add_argument("--model", help="Override model name")
    p_fork.add_argument("--cwd", help="Working directory")
    p_fork.add_argument("--handoff", help="Explicit handoff output file path")
    p_fork.add_argument("--timeout", type=int, default=600, help="Worker timeout in seconds")
    p_fork.add_argument("--dry-run", action="store_true", help="Print resolved command without running")
    p_fork.add_argument("--json", action="store_true", help="Output JSON result")
    p_fork.set_defaults(func=_cmd_fork)

    p_run = sub.add_parser("run", help="Run a multi-stage Brain/Worker DAG workflow JSON.")
    p_run.add_argument("workflow", help="Path to workflow JSON file")
    p_run.add_argument("--cwd", help="Working directory")
    p_run.add_argument("--max-workers", type=int, default=4, help="Max parallel workers per DAG wave")
    p_run.add_argument("--dry-run", action="store_true", help="Preview execution plan without spawning CLIs")
    p_run.add_argument("--json", action="store_true", help="Output JSON results")
    p_run.set_defaults(func=_cmd_run)

    p_goal = sub.add_parser("goal", help="Autonomously plan, execute, verify, and retry a natural-language goal.")
    p_goal.add_argument("objective", help="High-level goal description")
    p_goal.add_argument("--verify", help="Explicit verification command (e.g. 'pytest -q')")
    p_goal.add_argument("--max-retries", type=int, default=2, help="Auto fix->verify retries on failure (default: 2)")
    p_goal.add_argument("--no-brain-plan", action="store_true", help="Skip Brain LLM planning and use deterministic Scout->Coder->Verifier")
    p_goal.add_argument("--cwd", help="Working directory")
    p_goal.add_argument("--max-workers", type=int, default=4, help="Max parallel workers per wave")
    p_goal.add_argument("--dry-run", action="store_true", help="Preview planned stages without spawning CLIs")
    p_goal.add_argument("--json", action="store_true", help="Output JSON summary")
    p_goal.set_defaults(func=_cmd_goal)

    p_auto = sub.add_parser("auto", help="Auto-triage task size (small/medium/large) with 0 LLM tokens and route optimally.")
    p_auto.add_argument("task", help="Task description")
    p_auto.add_argument("--verify", help="Optional verification command")
    p_auto.add_argument("--max-retries", type=int, default=2, help="Auto retries for medium/large tasks")
    p_auto.add_argument("--cwd", help="Working directory")
    p_auto.add_argument("--max-workers", type=int, default=4, help="Max parallel workers per wave")
    p_auto.add_argument("--dry-run", action="store_true", help="Preview triage & execution plan without spawning CLIs")
    p_auto.add_argument("--json", action="store_true", help="Output JSON result")
    p_auto.set_defaults(func=_cmd_auto)

    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
