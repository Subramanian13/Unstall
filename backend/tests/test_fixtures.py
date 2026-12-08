import json
from datetime import timedelta

import pytest

from backend.app.models import entities as m
from backend.app.services.fixtures import REFERENCE_TIME, ROOT, generate


def test_fixture_generation_is_deterministic_and_complete():
    first = generate()
    assert first == generate()
    expected_counts = {
        m.Agency: 3, m.AgencyUser: 12, m.ClientCompany: 9, m.ClientContact: 9,
        m.Job: 24, m.Candidate: 120, m.Application: 168, m.StageHistory: 336,
        m.Interview: 48, m.Thread: 24, m.Message: 120, m.Activity: 24, m.Task: 24,
        m.ClientPolicy: 9, m.AgencyPolicy: 3, m.Playbook: 12,
    }
    assert {model: len(rows) for model, rows in first.items()} == expected_counts
    assert len({row["feedback_sla_hours"] for row in first[m.AgencyPolicy]}) == 3
    assert len({row["escalation"] for row in first[m.AgencyPolicy]}) == 3
    assert len({row["approval_requirements"] for row in first[m.AgencyPolicy]}) == 3
    assert all(row["created_at"].utcoffset() == timedelta(0) for rows in first.values() for row in rows)
    assert all(row["recipient"].endswith(".invalid") for row in first[m.Message])


def test_reference_time_shifts_dates_and_preserves_ids():
    shift = timedelta(days=11)
    for model, rows in generate().items():
        moved = generate(REFERENCE_TIME + shift)[model]
        assert [row["id"] for row in rows] == [row["id"] for row in moved]
        assert [row["created_at"] + shift for row in rows] == [row["created_at"] for row in moved]
    with pytest.raises(ValueError, match="timezone"):
        generate(REFERENCE_TIME.replace(tzinfo=None))


def test_ground_truth_is_separate_from_generated_rows():
    evaluation = json.loads((ROOT / "evals/ground_truth.json").read_text())
    expected = [label for labels in evaluation["agencies"].values() for label in labels]
    assert len(set(expected)) == 10
    assert len(expected) == len(generate()[m.Job])
    assert all(
        label not in repr(rows) for rows in generate().values() for label in set(expected)
    )
