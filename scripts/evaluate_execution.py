"""Run the four paid Slice 4 investigation/planning cases from the isolated API container."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import json
import os
from time import monotonic

import httpx

INVESTIGATION_MAX = Decimal(".10")
PLAN_MAX = Decimal(".04")
from backend.app.core.identity import fixture_id

CASES = (
    ("response", "copperbyte-staffing", 6, ["client_feedback_delay"]),
    ("no_response", "meridian-search", 0, ["client_feedback_delay"]),
    ("healthy", "meridian-search", 7, []),
    ("multiple", "meridian-search", 6, ["client_feedback_delay", "interview_scheduling_delay"]),
)


def run(case):
    name, agency, number, expected = case
    start = monotonic()
    row = {"case": name, "agency": agency, "fixture_index": number, "expected_categories": expected}
    try:
        operator = next(entry for entry in json.loads(os.environ["UNSTALL_CREDENTIALS"])
                        if entry["agency"] == agency and entry["name"] == "operator")
        with httpx.Client(base_url="http://127.0.0.1:8000", timeout=140, trust_env=False,
                          headers={"Authorization": f"Bearer {operator['token']}"}) as client:
            prefix = f"/agencies/{agency}"
            limits = client.get(f"{prefix}/investigations/configuration")
            limits.raise_for_status()
            if Decimal(str(limits.json()["max_cost_usd"])) > INVESTIGATION_MAX:
                return {**row, "error": "configuration_exceeds_reservation"}
            if limits.json()["model"] != "gpt-5.4-mini":
                return {**row, "error": "unexpected_model"}
            response = client.post(f"{prefix}/investigations",
                                   json={"job_id": str(fixture_id(f"{agency}/job/{number}"))})
            row["investigation_http"] = response.status_code
            row["investigation"] = response.json()
            if response.status_code != 201:
                return row
            output = client.post(f"{prefix}/recovery-plans", json={"investigation_id": response.json()["id"]})
            row["plan_http"] = output.status_code
            row["plan"] = output.json()
    except Exception as error:
        row["error"] = type(error).__name__
    return {**row, "investigation_and_planning_seconds": round(monotonic() - start, 3)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--spending-cap", type=Decimal, required=True)
    args = parser.parse_args()
    reserve = (INVESTIGATION_MAX + PLAN_MAX) * (len(CASES) + 1)
    if not reserve <= args.spending_cap <= Decimal("1.00"):
        parser.error("Four cases and one follow-up require a USD 0.70 estimated reservation")
    if not os.getenv("OPENAI_API_KEY", "").strip():
        parser.error("openai_key_missing")
    with ThreadPoolExecutor(max_workers=2) as executor:
        for row in executor.map(run, CASES):
            print(json.dumps(row), flush=True)


if __name__ == "__main__":
    main()
