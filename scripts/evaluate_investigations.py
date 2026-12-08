import argparse
import json
import statistics
from collections import Counter
from datetime import datetime
from pathlib import Path

from backend.app.core.identity import fixture_id
from scripts.investigate import api_client, list_pages

LABELS = Path(__file__).resolve().parents[1] / "evals/ground_truth.json"
EXPECTED = {
    "delayed_client_feedback": {"client_feedback_delay"},
    "candidate_disengagement": {"candidate_followup_delay"},
    "interview_scheduling_delay": {"interview_scheduling_delay"},
    "offer_approval_delay": {"offer_approval_delay"},
    "changing_requirements": {"requirements_conflict"},
    "missed_recruiter_commitment": {"missed_recruiter_commitment"},
    "simultaneous_blockers": {"client_feedback_delay", "interview_scheduling_delay"},
    "healthy": set(), "legitimate_pause": set(), "contradictory_evidence": set(),
}
SMOKE_CASES = {"delayed_client_feedback", "healthy", "contradictory_evidence"}


def score(rows, annotations):
    counts = {category: Counter() for category in set().union(*EXPECTED.values())}
    for row in rows:
        if not row.get("scorable"):
            continue
        expected = EXPECTED[row["label"]]
        predicted = set(row["predicted"])
        for category, total in counts.items():
            total["tp"] += int(category in expected & predicted)
            total["fp"] += int(category in predicted - expected)
            total["fn"] += int(category in expected - predicted)

    def divide(a, b):
        return a / b if b else None

    def prf(count):
        tp, fp, fn = count["tp"], count["fp"], count["fn"]
        return {"precision": divide(tp, tp + fp), "recall": divide(tp, tp + fn),
                "f1": divide(2 * tp, 2 * tp + fp + fn)}

    scorable = [row for row in rows if row.get("scorable")]
    per_label = {category: prf(count) for category, count in sorted(counts.items())}
    f1 = [values["f1"] for values in per_label.values() if values["f1"] is not None]
    confirmations = [(row["job_id"], category) for row in scorable for category in row["predicted"]]
    judgments = [annotations[job][category] for job, category in confirmations
                 if category in annotations.get(job, {})]
    if any(type(value) is not bool for value in judgments):
        raise ValueError("Evidence support annotations must be booleans")

    def rate(label, predicate):
        subset = [row for row in scorable if row["label"] == label]
        return divide(sum(predicate(row) for row in subset), len(subset))

    return {
        "scorable_jobs": len(scorable), "failed_or_unscorable_jobs": len(rows) - len(scorable),
        "micro": prf(sum(counts.values(), Counter())), "macro_f1": statistics.mean(f1) if f1 else None,
        "per_category": per_label,
        "healthy_false_positive_rate": rate("healthy", lambda row: bool(row["predicted"])),
        "healthy_recognition": rate("healthy", lambda row: row["health"] == "healthy"),
        "pause_recognition": rate("legitimate_pause", lambda row: row["health"] == "paused"),
        "correct_abstention": rate("contradictory_evidence",
                                    lambda row: row["health"] == "uncertain" and not row["predicted"]),
        "citation_validity": divide(sum(row["valid_citations"] for row in scorable),
                                    sum(row["citations"] for row in scorable)),
        "independent_evidence_support_correctness": divide(sum(judgments), len(judgments)),
        "independent_evidence_support_reviewed": len(judgments),
        "total_confirmed_findings": len(confirmations),
        "mean_additional_tool_calls": statistics.mean(row["metrics"]["tool_calls"] for row in scorable)
        if scorable else None,
        "mean_latency_ms": statistics.mean(row["metrics"]["duration_ms"] for row in scorable)
        if scorable else None,
        "input_tokens": sum(row.get("metrics", {}).get("input_tokens", 0) for row in rows) if scorable else None,
        "output_tokens": sum(row.get("metrics", {}).get("output_tokens", 0) for row in rows) if scorable else None,
        "estimated_cost_usd": sum(row["metrics"]["estimated_cost_usd"] for row in rows)
        if rows and all(row.get("metrics", {}).get("estimated_cost_usd") is not None for row in rows) else None,
    }


def run_case(agency, index, label, reference, per_run_cap, *, job_id=None, expected_prompt=None):
    job_id = job_id or str(fixture_id(f"{agency}/job/{index}"))
    row = {"agency": agency, "job_id": job_id, "label": label}
    path = f"/agencies/{agency}/investigations"
    with api_client(agency) as client:
        try:
            config = client.get(f"{path}/configuration")
            config.raise_for_status()
            deployed = config.json()
            if deployed["max_cost_usd"] > per_run_cap or datetime.fromisoformat(deployed["reference_time"]) != reference:
                return {**row, "scorable": False, "error": "fixture_clock_or_budget_configuration_mismatch"}
            response = client.post(path, json={"job_id": job_id})
            result = response.json()
            if "id" not in result:
                return {**row, "scorable": False, "error": result.get("detail", "api_error")}
            investigation = f"{path}/{result['id']}"
            evidence = {(entry["evidence"]["evidence_id"], entry["snapshot_hash"])
                        for entry in list_pages(client, f"{investigation}/evidence")}
            trace_url = f"{investigation}/trace"
            trace_header = client.get(trace_url)
            trace_header.raise_for_status()
            prompt_version = trace_header.json()["prompt_version"]
            trace = list(list_pages(client, trace_url))
        except (ValueError, KeyError, OSError):
            return {**row, "scorable": False, "error": "invalid_api_response"}
        except Exception as error:
            return {**row, "scorable": False, "error": type(error).__name__}
    citations = [(item["evidence_id"], item["snapshot_hash"])
                 for finding in result["findings"] for item in finding["evidence"]]
    return {
        **row, "investigation_id": result["id"], "model": deployed["model"],
        "scorable": (response.is_success and result["status"] in {"completed", "partial"}
                     and (expected_prompt is None or expected_prompt == prompt_version)),
        "prompt_version": prompt_version, "status": result["status"],
        "validation_errors": result["validation_errors"], "contradictions": result["contradictions"],
        "findings": result["findings"],
        "predicted": sorted({finding["category"] for finding in result["findings"]}),
        "health": result["health"], "termination_reason": result["termination_reason"],
        "citations": len(citations), "valid_citations": sum(citation in evidence for citation in citations),
        "metrics": result["metrics"], "trace": trace,
    }


def main():
    parser = argparse.ArgumentParser(description="Evaluate the synthetic development benchmark through the API.")
    parser.add_argument("--mode", choices=("smoke", "full"), default="smoke")
    parser.add_argument("--per-run-cap", type=float, default=0.10)
    parser.add_argument("--spending-cap", type=float, required=True)
    parser.add_argument("--smoke-report", type=Path)
    parser.add_argument("--annotations", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not 0 < args.per_run_cap <= args.spending_cap:
        parser.error("Supply a positive per-run cap and a sufficient total spending cap")
    labels = json.loads(LABELS.read_text())
    cases = [(agency, index, label) for agency, jobs in labels["agencies"].items() for index, label in enumerate(jobs)]
    if args.mode == "smoke":
        first = {}
        for case in cases:
            if case[2] in SMOKE_CASES:
                first.setdefault(case[2], case)
        cases = list(first.values())
    elif not args.smoke_report:
        parser.error("Pass a successful live --smoke-report before running the full benchmark")
    else:
        smoke = json.loads(args.smoke_report.read_text())
        if smoke["mode"] != "smoke" or smoke["scores"]["scorable_jobs"] != 3 or any(
            row.get("metrics", {}).get("model_calls", 0) < 1 for row in smoke["jobs"]
        ):
            parser.error("The smoke report must contain three successful live model cases")
    worst_case = args.per_run_cap * len(cases)
    print(f"Estimated maximum under the configured per-run cap: USD {worst_case:.4f}", flush=True)
    if worst_case > args.spending_cap + 1e-9:
        parser.error("The benchmark estimate exceeds the evaluation spending cap")
    reference = datetime.fromisoformat(labels["reference"])
    annotations = json.loads(args.annotations.read_text()) if args.annotations else {}
    rows = []
    for agency, index, label in cases:
        row = run_case(agency, index, label, reference, args.per_run_cap)
        rows.append(row)
        if row.get("error") in {"openai_key_missing", "fixture_clock_or_budget_configuration_mismatch"}:
            break
    report = {"mode": args.mode, "estimated_budget_usd": worst_case, "jobs": rows,
              "scores": score(rows, annotations), "complete": len(rows) == len(cases)}
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report["scores"], indent=2))
    if not report["complete"] or report["scores"]["failed_or_unscorable_jobs"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
