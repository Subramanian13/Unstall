import json
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from random import Random

from backend.app.core.identity import fixture_id
from backend.app.models import entities as m

ROOT = Path(__file__).resolve().parents[3]
REFERENCE_TIME = datetime(2026, 11, 24, 15, tzinfo=UTC)
SEED = 20261124
FIRST_NAMES = ("Ada", "Amir", "Bela", "Cleo", "Dara", "Eli", "Farah", "Ivo", "Jaya", "Kian",
               "Lio", "Mae", "Nico", "Ona", "Pia", "Rafi", "Sana", "Tess", "Uma", "Zev")
LAST_NAMES = ("Alderfen", "Brindlewick", "Cairnwell", "Dunmere", "Eastverne", "Fenwicke",
              "Goldmere", "Hartquill", "Ironvale", "Junewick")


def generate(reference: datetime = REFERENCE_TIME) -> dict:
    if reference.tzinfo is None or reference.utcoffset() is None:
        raise ValueError("Reference time must include a timezone")
    reference = reference.astimezone(UTC)
    rng = Random(SEED)
    catalog = json.loads((ROOT / "data/fixtures/catalog.json").read_text())
    signals = json.loads((ROOT / "data/scenarios/signals.json").read_text())
    data = defaultdict(list)
    names = [(first, last) for first in FIRST_NAMES for last in LAST_NAMES]
    rng.shuffle(names)
    opened = reference - timedelta(days=30)

    for agency_index, agency in enumerate(catalog):
        slug = agency["slug"]
        domain = f"{slug}.invalid"
        tenant_id = fixture_id(slug)

        def add(model, key, when=opened, **fields):
            row_id = fixture_id(f"{slug}/{key}")
            data[model].append(dict(id=row_id, tenant_id=tenant_id, created_at=when, **fields))
            return row_id

        data[m.Agency].append(dict(id=tenant_id, slug=slug, name=agency["name"],
                                   specialty=agency["specialty"], created_at=opened))
        policy = dict(feedback_sla_hours=agency["sla"], escalation=agency["escalation"],
                      approval_requirements=agency["approval"])
        add(m.AgencyPolicy, "policy", **policy)

        recruiters = []
        for index, name in enumerate(agency["recruiters"]):
            email = f"{name.split()[0].lower()}@{domain}"
            user_id = add(m.AgencyUser, f"user/{index}", name=name, email=email,
                          role="Account lead" if index == 0 else "Recruiter")
            recruiters.append((user_id, email))

        clients = []
        for index, name in enumerate(agency["clients"]):
            company_id = add(m.ClientCompany, f"client/{index}", name=name, industry=agency["industry"])
            email = f"panel@{name.lower().replace(' ', '-')}.invalid"
            first, last = names.pop()
            add(m.ClientContact, f"contact/{index}", company_id=company_id,
                name=f"{first} {last}", email=email, role="Hiring sponsor")
            add(m.ClientPolicy, f"client-policy/{index}", **{
                **policy, "company_id": company_id, "feedback_sla_hours": agency["sla"] + index * 4,
                "escalation": f"{policy['escalation']} Use {name}'s agreed contact.",
            })
            clients.append((company_id, email, name))

        for title, body in (
            ("Request a dated feedback commitment", "Check the interview and the applicable SLA. Ask for a named owner and date."),
            ("Resolve a calendar handoff", "Confirm participant availability before proposing a new panel window."),
            ("Verify a hiring pause", "Verify the approver and review date before creating any follow-up task."),
            ("Clarify missing or conflicting evidence", "Compare timestamps and source records. Ask the owner to confirm the authoritative record."),
        ):
            add(m.Playbook, f"playbook/{title}", title=title, body=body)

        candidates = []
        for index in range(40):
            first, last = names.pop()
            email = f"{first.lower()}.{last.lower()}@candidate.invalid"
            candidate_id = add(m.Candidate, f"candidate/{index}", name=f"{first} {last}",
                               email=email, focus=agency["specialty"])
            candidates.append((candidate_id, email))

        for job_index, title in enumerate(agency["jobs"]):
            signal = signals[(agency_index * 4 + job_index) % len(signals)]
            prefix = f"job/{job_index}"
            recruiter_id, recruiter_email = recruiters[job_index % len(recruiters)]
            company_id, client_email, client_name = clients[job_index % len(clients)]
            entered = reference - timedelta(hours=signal["age_hours"])
            requirements = signal.get("requirements_update", agency["requirements"])
            job_id = add(m.Job, prefix, company_id=company_id, recruiter_id=recruiter_id, title=title,
                         status="paused" if signal.get("paused") else "open", requirements=requirements,
                         updated_at=entered)
            candidate_pool = [
                candidates[(job_index * 5 + slot) % len(candidates)] for slot in range(5)
            ]
            candidate_pool.extend(rng.sample([item for item in candidates if item not in candidate_pool], 2))

            for number, (candidate_id, _) in enumerate(candidate_pool):
                app_key = f"{prefix}/application/{number}"
                created = entered - timedelta(days=rng.randint(2, 6), hours=number)
                stage = signal["stage"] if number < 2 else "screen"
                app_id = add(m.Application, app_key, created, job_id=job_id, candidate_id=candidate_id,
                             stage=stage, stage_entered_at=entered)
                add(m.StageHistory, f"{app_key}/intake", created, application_id=app_id, stage="submitted")
                add(m.StageHistory, f"{app_key}/current", entered, application_id=app_id, stage=stage)
                if number < 2:
                    status = signal.get("second_interview", signal["interview"]) if number else signal["interview"]
                    start = entered - timedelta(hours=2 + number, minutes=15 * (job_index % 4))
                    if status == "scheduled":
                        start = reference + timedelta(days=1 + job_index % 3, hours=number)
                    add(m.Interview, f"{app_key}/interview", created + timedelta(hours=2),
                        application_id=app_id, recruiter_id=recruiter_id, title=f"{title} panel",
                        status=status, starts_at=start if status != "pending" else None,
                        ends_at=start + timedelta(minutes=45) if status != "pending" else None)

            thread_id = add(m.Thread, f"{prefix}/thread", entered - timedelta(hours=4), job_id=job_id,
                            subject=f"{client_name} | {title} next steps")
            responder_email = candidate_pool[0][1] if signal.get("candidate_reply") else client_email
            messages = [f"Starting this thread for the {title} process.", *signal["messages"],
                        f"I have updated the internal handoff for {title}."]
            for number, body in enumerate(messages):
                sender, recipient = (responder_email, recruiter_email) if number == 2 else (
                    recruiter_email, responder_email
                )
                add(m.Message, f"{prefix}/message/{number}", entered + timedelta(hours=number - 4),
                    thread_id=thread_id, sender=sender, recipient=recipient, body=body,
                    state="received" if sender == responder_email else "historical_outbound")
            add(m.Activity, f"{prefix}/activity", entered, job_id=job_id, actor=recruiter_email,
                kind="note", body=signal["activity"])
            due_at = reference + timedelta(days=7) if signal.get("paused") else entered + timedelta(hours=24)
            add(m.Task, f"{prefix}/task", entered, job_id=job_id, assignee_id=recruiter_id,
                title=signal["task"], due_at=due_at, status="done" if signal.get("task_done") else "open")
    return dict(data)
