"""Verify the frozen host-only held-out set and emit observation-only seed code."""
import argparse
import hashlib
import json
from datetime import datetime, timedelta
from pathlib import Path

from backend.app.core.identity import fixture_id

ROOT = Path(__file__).resolve().parents[1] / "evals" / "heldout"


def verified(name):
    manifest = json.loads((ROOT / "manifest.json").read_text())
    payload = (ROOT / name).read_bytes()
    if hashlib.sha256(payload).hexdigest() != manifest[name]:
        raise ValueError(f"Frozen held-out hash mismatch for {name}")
    return json.loads(payload)


def record_id(agency, key):
    return fixture_id(f"{agency}/heldout-v1/{key}")


def frozen_labels():
    data = verified("labels.json")
    for case in data["cases"]:
        case["job_id"] = str(record_id(case["agency"], case["key"]))
    return data


def generate():
    data = verified("cases.json")
    reference = datetime.fromisoformat(data["reference"])
    rows = []

    for case in data["cases"]:
        agency, key = case["agency"], case["key"]
        entered = reference - timedelta(hours=case["hours"])
        created = entered - timedelta(days=10)
        recruiter = fixture_id(f"{agency}/user/0")
        client = fixture_id(f"{agency}/client/0")

        def add(table, kind, when, **fields):
            ident = record_id(agency, f"{key}/{kind}" if kind else key)
            rows.append((table, {
                "id": ident, "tenant_id": fixture_id(agency), "created_at": when, **fields,
            }))
            return ident

        job = add("jobs", "", created, company_id=client, recruiter_id=recruiter, title=case["title"],
                  status=case["status"], requirements=case["requirements"], updated_at=entered)
        email = f"{key}@heldout.candidate.invalid" if key != "h29" else f"{key}@candidate.invalid"
        candidate = add("candidates", "candidate", created, name=f"Fictional applicant {key}",
                        email=email, focus="Operations")
        application = add("applications", "application", created, job_id=job, candidate_id=candidate,
                          stage=case["stage"], stage_entered_at=entered)
        add("application_stage_history", "screen", created, application_id=application, stage="submitted")
        add("application_stage_history", "current", entered, application_id=application, stage=case["stage"])
        if case["interview"]:
            status = case["interview"]
            starts = reference + timedelta(days=2) if status == "scheduled" else None
            add("interviews", "interview", entered - timedelta(hours=3), application_id=application,
                recruiter_id=recruiter, title=f"{case['title']} panel", status=status, starts_at=starts,
                ends_at=starts + timedelta(minutes=40) if starts else None)
        if case["task"]:
            title, offset, state = case["task"]
            add("tasks", "task", entered, job_id=job, assignee_id=recruiter,
                due_at=reference + timedelta(hours=offset), title=title, status=state)
        if case["notes"]:
            thread = add("communication_threads", "thread", entered - timedelta(hours=5), job_id=job,
                         subject=f"{case['title']} hiring correspondence")
            for index, body in enumerate(case["notes"]):
                outbound = key in {"h01", "h02", "h03", "h19"} and index == 0
                external = email if key in {"h01", "h02", "h03", "h29"} else "panel@fixture.invalid"
                sender, recipient = ("recruiter@fixture.invalid", external) if outbound else (external, "recruiter@fixture.invalid")
                add("communication_messages", f"message/{index}", entered + timedelta(hours=index - 4),
                    thread_id=thread, sender=sender, recipient=recipient, body=body,
                    state="historical_outbound" if outbound else "received")
    return rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--emit-seed-python", action="store_true", required=True)
    parser.parse_args()
    # The generated script transfers observations only. Labels and the host generator stay outside the container.
    print("import datetime")
    print("from uuid import UUID")
    print("from sqlalchemy.dialects.postgresql import insert")
    print("from backend.app.db.session import session")
    print("from backend.app.models.entities import Base")
    print(f"rows = {generate()!r}")
    print("with session() as db, db.begin():")
    print("    for table, values in rows:")
    print("        db.execute(insert(Base.metadata.tables[table]).values(**values).on_conflict_do_nothing(index_elements=['id']))")
    print("print('Seeded held-out observations', len(rows))")


if __name__ == "__main__":
    main()
