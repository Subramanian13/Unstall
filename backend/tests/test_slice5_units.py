from pathlib import Path
import subprocess
from uuid import uuid4

from backend.app.recovery.contracts import repair_dependencies
from backend.app.schemas.recovery import PlanProposal


def test_observed_review_edge_is_repaired_without_changing_the_proposed_actions():
    finding, owner = uuid4(), uuid4()
    proposal = PlanProposal(actions=[
        {"action_type": "CREATE_INTERNAL_TASK", "finding_id": finding},
        {"action_type": "REQUEST_HUMAN_REVIEW", "finding_id": finding, "depends_on": [0]},
    ])
    fixed, repairs = repair_dependencies(proposal, owner)
    assert [action.action_type for action in fixed.actions] == [action.action_type for action in proposal.actions]
    assert fixed.actions[1].depends_on == [] and proposal.actions[1].depends_on == [0]
    assert repairs == [{"action_index": 1, "prerequisite_index": 0,
                        "reason": "dependency_has_no_verified_prerequisite"}]


def test_supported_dependencies_preserved_and_cycles_deferred_to_bounded_regeneration():
    finding, other, owner, recipient = uuid4(), uuid4(), uuid4(), uuid4()
    proposal = PlanProposal(actions=[
        {"action_type": "PREPARE_EMAIL_DRAFT", "finding_id": finding, "target_id": recipient, "audience": "client"},
        {"action_type": "SEND_CLIENT_EMAIL", "finding_id": finding, "target_id": recipient, "depends_on": [0]},
        {"action_type": "SCHEDULE_VERIFICATION", "finding_id": finding, "depends_on": [1, 3]},
        {"action_type": "CREATE_INTERNAL_TASK", "finding_id": other},
    ])
    fixed, repairs = repair_dependencies(proposal, owner)
    assert [item.depends_on for item in fixed.actions] == [[], [0], [1], []]
    assert [(item["action_index"], item["prerequisite_index"]) for item in repairs] == [(2, 3)]
    proposal.actions[0].depends_on = [1]
    assert repair_dependencies(proposal, owner) == (proposal, [])


def test_demo_reset_requires_explicit_confirmation_and_ownership(tmp_path, monkeypatch):
    root = Path(__file__).resolve().parents[2]
    docker = tmp_path / "docker"
    docker.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$DOCKER_LOG"\necho "unstall sandbox-db"\n')
    docker.chmod(0o700)
    log = tmp_path / "docker.log"
    monkeypatch.setenv("PATH", f"{tmp_path}:/bin:/usr/bin")
    monkeypatch.setenv("DOCKER_LOG", str(log))
    monkeypatch.setenv("DOCKER_HOST", "unix:///tmp/test-docker.sock")
    command = ["/bin/sh", str(root / "scripts/demo_compose.sh"), "reset"]
    assert subprocess.run(command, check=False, capture_output=True).returncode == 2
    assert not log.exists()
    assert subprocess.run([*command, "--delete-demo-data"], check=False, capture_output=True).returncode == 2
    assert log.read_text().splitlines()[0].startswith("volume inspect")
    assert "down" not in log.read_text()

    monkeypatch.setenv("DOCKER_HOST", "tcp://remote.example:2376")
    log.unlink()
    assert subprocess.run([*command, "--delete-demo-data"], check=False, capture_output=True).returncode == 2
    assert not log.exists()


def test_bounded_regeneration_stops_after_second_invalid_plan():
    from types import SimpleNamespace

    from backend.app.recovery.workflow import PlanningWorkflow

    events = []
    workflow = SimpleNamespace(event=lambda name, **details: events.append((name, details)))
    rejected = {"validation_errors": ["dependency_not_authorized"], "attempts": 1}
    assert PlanningWorkflow.repair(workflow, rejected) == "again"
    assert PlanningWorkflow.repair(workflow, {**rejected, "attempts": 2}) == "finish"
    assert events == [("repair_requested", {"reasons": ["dependency_not_authorized"]})]
