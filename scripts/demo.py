"""Select and operate a fictional scenario through the existing local APIs."""
import argparse
import json
import os
from decimal import Decimal
from uuid import UUID
from time import monotonic

import httpx

from backend.app.core.identity import fixture_id
from backend.app.db.session import session
from backend.app.execution import store
from backend.app.models.entities import Job

SCENARIOS = {
    "A": ("copperbyte-staffing", 6, ["client_feedback_delay"]),
    "B": ("meridian-search", 5, ["missed_recruiter_commitment"]),
    "C": ("meridian-search", 6, ["client_feedback_delay", "interview_scheduling_delay"]),
    "D": ("meridian-search", 0, ["client_feedback_delay"]),
    "E": ("meridian-search", 7, []),
    "F": ("shiftbridge-contracts", 2, ["client_feedback_delay"]),
}
REGRESSIONS = {"predeadline": ("shiftbridge-contracts", 7, [])}


def api(agency, role):
    token = next(entry["token"] for entry in json.loads(os.environ["UNSTALL_CREDENTIALS"])
                 if entry["agency"] == agency and entry["name"] == role)
    return httpx.Client(base_url=f"http://127.0.0.1:8000/agencies/{agency}/",
                        headers={"Authorization": f"Bearer {token}"}, timeout=180, trust_env=False)


def response(client, method, path, **kw):
    result = client.request(method, path, **kw)
    return result.status_code, result.json()


def plan_case(key, case):
    agency, index, expected = case
    started = monotonic()
    row = {"case": key, "agency": agency, "expected": expected}
    with api(agency, "operator") as client:
        status, cfg = response(client, "GET", "investigations/configuration")
        if status != 200 or cfg["model"] != "gpt-5.4-mini" or Decimal(str(cfg["max_cost_usd"])) > Decimal(".10"):
            return {**row, "error": "provider_configuration_outside_reservation"}
        status, result = response(client, "POST", "investigations",
                                  json={"job_id": str(fixture_id(f"{agency}/job/{index}"))})
        row.update(investigation_http=status, investigation=result)
        if status == 201:
            status, plan = response(client, "POST", "recovery-plans", json={"investigation_id": result["id"]})
            row.update(plan_http=status, plan=plan)
    return {**row, "investigation_and_planning_seconds": round(monotonic() - started, 3)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list")
    live = sub.add_parser("plan")
    live.add_argument("case", nargs="+", choices=[*SCENARIOS, *REGRESSIONS])
    live.add_argument("--spending-cap", required=True, type=Decimal)
    for command in ("execute", "status", "approvals"):
        child = sub.add_parser(command)
        child.add_argument("case", choices=SCENARIOS)
        child.add_argument("id")
        if command == "execute":
            child.add_argument("--version", type=int, required=True)
    sub.add_parser("pause-fixture-f")
    approval = sub.add_parser("approve")
    approval.add_argument("case", choices=SCENARIOS)
    approval.add_argument("id")
    approval.add_argument("payload_hash")
    args = parser.parse_args()
    if os.getenv("UNSTALL_DEMO_SANDBOX") != "1":
        parser.error("Run inside the designated demo Compose API container")
    if args.command == "list":
        print(json.dumps(SCENARIOS))
        return
    if args.command == "plan":
        unique = list(dict.fromkeys(args.case))
        if not Decimal(".14") * len(unique) <= args.spending_cap <= Decimal("1.00"):
            parser.error("Reserve $0.14 per case, up to the authorized budget")
        if not os.getenv("OPENAI_API_KEY", "").strip():
            parser.error("openai_key_missing")
        for name in unique:
            try:
                row = plan_case(name, (SCENARIOS | REGRESSIONS)[name])
            except (httpx.HTTPError, KeyError, ValueError) as error:
                row = {"case": name, "error": type(error).__name__, "usage_complete": False}
            print(json.dumps(row), flush=True)
            metrics = row.get("investigation", {}).get("metrics")
            plan = row.get("plan", {})
            traces = plan.get("trace", [])
            if (not metrics or not metrics.get("usage_complete")
                    or row.get("plan_http", 201) != 201
                    or (traces and not traces[-1].get("usage_complete"))):
                break
        return
    if args.command == "pause-fixture-f":
        agency, index, _ = SCENARIOS["F"]
        with session() as db, db.begin():
            repo = store.scoped(db, fixture_id(agency))
            job = repo.get(Job, fixture_id(f"{agency}/job/{index}"))
            if job is None:
                parser.error("Demo fixture F is missing")
            job.status, job.updated_at = "paused", store.now()
            print(json.dumps({"job_id": str(job.id), "status": job.status}))
        return
    UUID(args.id)
    agency = SCENARIOS[args.case][0]
    role = "recovery-approver" if args.command == "approve" else "operator"
    with api(agency, role) as client:
        if args.command == "execute":
            status, data = response(client, "POST", f"recovery-plans/{args.id}/execute",
                                    json={"expected_version": args.version})
        elif args.command == "status":
            status, data = response(client, "GET", f"executions/{args.id}")
            if status == 200:
                for resource in ("actions", "trace", "verifications", "verification-schedule"):
                    _, data[resource] = response(client, "GET", f"executions/{args.id}/{resource}")
        elif args.command == "approvals":
            status, page = response(client, "GET", "approvals", params={"limit": 50})
            data = [row for row in page["records"] if row["plan_id"] == args.id] if status == 200 else page
        else:
            status, data = response(client, "POST", f"approvals/{args.id}/approve",
                                    json={"expected_payload_hash": args.payload_hash})
    print(json.dumps(data, indent=2))
    if status >= 400:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
