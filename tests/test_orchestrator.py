import pytest
from agentfork.core.config import DEFAULT_CONFIG
from agentfork.core.orchestrator import resolve_stage_route, run_workflow
from agentfork.core.schema import WorkerStage


def test_role_routing_and_1x_agy_command(tmp_path):
    stages = [
        WorkerStage(name="scout", role="scout", prompt="Find entrypoints"),
        WorkerStage(name="code", role="coder", prompt="Edit file", depends_on=["scout"]),
        WorkerStage(name="qa", role="verifier", cli="pi", model="google/gemini-2.5-flash", prompt="Test", depends_on=["code"]),
    ]
    results = run_workflow(stages, cfg=DEFAULT_CONFIG, work_dir=str(tmp_path), dry_run=True)
    by_name = {r.stage: r for r in results}

    # Scout uses agy flash WITHOUT --agent (1x quota!)
    assert by_name["scout"].cli == "agy"
    assert by_name["scout"].model == "flash"
    assert "--agent" not in by_name["scout"].command

    # Coder uses codex exec
    assert by_name["code"].cli == "codex"
    assert by_name["code"].command[:2] == ["codex", "exec"]

    # Verifier uses overridden pi
    assert by_name["qa"].cli == "pi"
    assert by_name["qa"].command[:4] == ["pi", "-p", "--model", "google/gemini-2.5-flash"]


def test_cycle_detection(tmp_path):
    stages = [
        WorkerStage(name="a", role="scout", prompt="A", depends_on=["b"]),
        WorkerStage(name="b", role="coder", prompt="B", depends_on=["a"]),
    ]
    with pytest.raises(ValueError, match="Cycle"):
        run_workflow(stages, cfg=DEFAULT_CONFIG, work_dir=str(tmp_path), dry_run=True)


def test_invalid_cli_raises():
    with pytest.raises(ValueError, match="Unsupported CLI"):
        resolve_stage_route(WorkerStage(name="x", role="scout", cli="unknown", prompt="hi"), DEFAULT_CONFIG)
