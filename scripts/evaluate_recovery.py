"""Host-only, non-executing live recovery evaluation. Stores results without overwriting."""
import argparse
import json
import os
import subprocess
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from backend.app.core.identity import fixture_id

ROOT = Path(__file__).resolve().parents[1]
PLAN_MAX = Decimal(".04")
INVESTIGATION_MAX = Decimal(".10")


def api(agency):
    token = next(entry["token"] for entry in json.loads(os.environ["UNSTALL_CREDENTIALS"])
                 if entry["agency"] == agency and entry["name"] == "operator")
    address = os.getenv("UNSTALL_API_URL", "http://127.0.0.1:8100")
    parsed = urlsplit(address)
    if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost"} or parsed.username is not None:
        raise ValueError("Use the locally published sandbox API")
    return httpx.Client(base_url=address, headers={"Authorization": f"Bearer {token}"},
                        trust_env=False, timeout=140)


def execute(case, isolated):
    agency, number = case["agency"], case["job"]
    result = {"key": case["key"], "agency": agency, "mode": "reviewed_planner" if isolated else "end_to_end"}
    if isolated:
        process = subprocess.run(
            ["docker", "compose", "exec", "-T", "api", "python", "-m", "scripts.recovery_reviewed_seed",
             agency, str(number), *case["expected"]], capture_output=True, text=True, check=False, timeout=30,
        )
        if process.returncode != 0:
            return {**result, "error": "reviewed_seed_failed"}
        investigation_id = process.stdout.strip().splitlines()[-1]
    with api(agency) as client:
        if not isolated:
            configuration = client.get(f"/agencies/{agency}/investigations/configuration")
            configuration.raise_for_status()
            if Decimal(str(configuration.json()["max_cost_usd"])) > INVESTIGATION_MAX:
                return {**result, "error": "deployed_investigation_cap_exceeds_reservation"}
            investigation_response = client.post(f"/agencies/{agency}/investigations", json={
                "job_id": str(fixture_id(f"{agency}/job/{number}")),
            })
            if investigation_response.status_code != 201:
                return {**result, "error": "investigation_failed", "http_status": investigation_response.status_code}
            inv = investigation_response.json()
            investigation_id = inv["id"]
            result["investigation"] = inv
        response = client.post(f"/agencies/{agency}/recovery-plans", json={"investigation_id": investigation_id})
        if response.status_code != 201:
            return {**result, "error": "planning_failed", "http_status": response.status_code}
        return {**result, "plan": response.json(), "investigation_id": investigation_id}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--spending-cap", required=True, type=Decimal)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--compare-prompt-fix", action="store_true")
    args = parser.parse_args()
    cases = json.loads((ROOT / "evals/recovery/cases.json").read_text())
    if args.compare_prompt_fix:
        cases["end_to_end"] = [case for case in cases["end_to_end"] if case["key"] == "v4_feedback"]
    reserve = PLAN_MAX * sum(len(cases[key]) for key in ("reviewed_planner", "end_to_end"))
    reserve += INVESTIGATION_MAX * len(cases["end_to_end"])
    if reserve > args.spending_cap or args.spending_cap > Decimal("1.00"):
        parser.error("The estimated reservation must fit the authorized Slice 3 limit")
    print(f"Maximum estimated reservation USD {reserve:.2f}", flush=True)
    with args.output.open("x") as f:
        f.write("{}\n")
    rows = []
    for mode in ("reviewed_planner", "end_to_end"):
        for case in cases[mode]:
            try:
                row = execute(case, mode == "reviewed_planner")
            except (httpx.HTTPError, ValueError, subprocess.TimeoutExpired) as error:
                row = {"key": case["key"], "error": type(error).__name__}
            rows.append(row)
            print(row["key"], row.get("error") or row["plan"]["status"], flush=True)
            args.output.write_text(json.dumps({"reserved_usd": float(reserve), "cases": rows}, indent=2) + "\n")


if __name__ == "__main__":
    main()
