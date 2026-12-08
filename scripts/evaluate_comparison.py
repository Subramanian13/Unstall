"""Host-only Slice 2.2 evaluator. Reserve the full per-job estimate before dispatching."""
import argparse
import json
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime
from decimal import Decimal
from math import ceil
from pathlib import Path

from scripts.evaluate_investigations import EXPECTED, LABELS, run_case

ROOT = LABELS.parent
PER_JOB = Decimal("0.10")
TOTAL = Decimal("3.00")
CAPS = {"v2_development": Decimal(".90"), "v3_development": Decimal(".95"), "v3_heldout": Decimal("1.15")}
VERSION = "comparison-v1"


def summarize(rows, annotations=None):
    annotations = {} if annotations is None else annotations
    totals = {label: Counter() for label in set().union(*EXPECTED.values())}
    scorable = [row for row in rows if row.get("scorable")]
    supported_matches = reviewed = supported = predictions = multi_found = multi_expected = healthy = pauses = abstain = 0
    healthy_fp = healthy_correct = pause_correct = abstain_correct = 0
    tool_calls = repairs = reinvestigations = duplicate_calls = 0
    phases = {}

    def divide(top, bottom):
        return top / bottom if bottom else None

    def prf(counts):
        tp, fp, fn = (counts[k] for k in ("tp", "fp", "fn"))
        return {"tp": tp, "fp": fp, "fn": fn, "precision": divide(tp, tp + fp),
                "recall": divide(tp, tp + fn), "f1": divide(2 * tp, 2 * tp + fp + fn)}

    for row in scorable:
        expected = set(row["expected"])
        predicted = set(row["predicted"])
        for category in expected | predicted:
            totals.setdefault(category, Counter())[
                "tp" if category in expected and category in predicted else "fp" if category in predicted else "fn"
            ] += 1
        if len(expected) > 1:
            multi_found += len(expected & predicted)
            multi_expected += len(expected)
        if row["expected_health"] == "healthy":
            healthy += 1
            healthy_fp += bool(predicted)
            healthy_correct += row["health"] == "healthy"
        if row["expected_health"] == "paused":
            pauses += 1
            pause_correct += row["health"] == "paused"
        if row["expected_health"] == "uncertain":
            abstain += 1
            abstain_correct += row["health"] == "uncertain" and not predicted
        for category in predicted:
            predictions += 1
            judgment = annotations.get(row["job_id"], {}).get(category)
            if judgment is not None:
                reviewed += 1
                supported += judgment is True
                supported_matches += judgment is True and category in expected
    for row in rows:
        metrics = row.get("metrics", {})
        tool_calls += metrics.get("tool_calls", 0)
        repairs += metrics.get("repairs", 0)
        for event in row.get("trace", []):
            reinvestigations += event["node"] == "reinvestigate"
            duplicate_calls += event.get("outcome") == "duplicate"
            if event["node"] == "model":
                phase = phases.setdefault(event.get("phase", "unknown"), Counter())
                phase.update({key: event.get(key, 0) for key in ("input_tokens", "output_tokens", "context_bytes")})

    per_category = {category: prf(counts) for category, counts in sorted(totals.items())}
    f1 = [item["f1"] for item in per_category.values() if item["f1"] is not None]
    latencies = sorted(row["metrics"]["duration_ms"] for row in rows if row.get("metrics"))
    costs = [row.get("metrics", {}).get("estimated_cost_usd") for row in rows]
    valid = sum(row["valid_citations"] for row in scorable)
    citations = sum(row["citations"] for row in scorable)
    expected_labels = sum(len(row["expected"]) for row in scorable)
    return {
        "scorable": len(scorable), "unscorable": len(rows)-len(scorable), "micro": prf(sum(totals.values(), Counter())),
        "macro_f1": divide(sum(f1), len(f1)), "per_category": per_category,
        "healthy": {"false_positives": healthy_fp, "recognized": healthy_correct, "total": healthy},
        "paused": {"recognized": pause_correct, "total": pauses},
        "abstention": {"correct": abstain_correct, "total": abstain},
        "multiple_blockers": {"matched": multi_found, "expected": multi_expected},
        "citations": {"valid": valid, "total": citations},
        "review": {"supported": supported, "reviewed": reviewed, "predicted": predictions,
                   "precision": divide(supported_matches, predictions) if reviewed == predictions else None,
                   "recall": divide(supported_matches, expected_labels) if reviewed == predictions else None},
        "statuses": dict(Counter(row.get("status") or "unscorable" for row in rows)),
        "tool_calls": tool_calls, "duplicate_calls": duplicate_calls, "repairs": repairs,
        "reinvestigations": reinvestigations, "model_phases": phases,
        "p50_ms": latencies[ceil(len(latencies)*.5)-1] if latencies else None,
        "p95_ms": latencies[ceil(len(latencies)*.95)-1] if latencies else None,
        "input_tokens": sum(row.get("metrics", {}).get("input_tokens", 0) for row in rows),
        "output_tokens": sum(row.get("metrics", {}).get("output_tokens", 0) for row in rows),
        "estimated_cost_usd": sum(costs) if rows and None not in costs else None,
        "estimated_cost_per_job_usd": divide(sum(costs), len(rows)) if rows and None not in costs else None,
    }


def load_cases(batch):
    if batch == "v3_heldout":
        from scripts.heldout_cases import frozen_labels
        data = frozen_labels()
        return datetime.fromisoformat(data["reference"]), data["cases"]
    data = json.loads(LABELS.read_text())
    return datetime.fromisoformat(data["reference"]), [
        {"agency": agency, "index": index, "label": label, "expected": sorted(EXPECTED[label]),
         "expected_health": {"healthy": "healthy", "legitimate_pause": "paused",
                             "contradictory_evidence": "uncertain"}.get(label, "blocked")}
        for agency, labels in data["agencies"].items() for index, label in enumerate(labels)
    ]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("batch", choices=CAPS)
    args = parser.parse_args()
    batch = args.batch
    destination = ROOT / "results" / f"{batch}.json"
    if destination.exists():
        parser.error(f"Refusing to overwrite {destination}")
    reference, cases = load_cases(batch)
    prompt = "investigation-v2" if batch.startswith("v2") else "investigation-v3"
    cap = CAPS[batch]
    print(f"{batch}: {len(cases)} planned, USD {cap} batch cap, USD {PER_JOB} reserved per in-flight case", flush=True)
    print(f"Planning estimate at USD .03 per case: USD {len(cases)*Decimal('.03')}", flush=True)
    charged = Decimal(0)
    rows = {}
    status = "running"
    destination.touch(exist_ok=False)

    def save():
        ordered = [row for _, row in sorted(rows.items())]
        data = {"batch": batch, "methodology": VERSION, "planned": len(cases), "complete": len(rows) == len(cases),
                "execution_status": status, "batch_cap_usd": float(cap), "slice_cap_usd": float(TOTAL),
                "per_job_cap_usd": float(PER_JOB), "budget_charged_usd": float(charged),
                "jobs": ordered, "scores": summarize(ordered)}
        temporary = destination.with_suffix(".tmp")
        temporary.write_text(json.dumps(data, indent=2) + "\n")
        temporary.replace(destination)
        return data

    def evaluate(case):
        row = run_case(case["agency"], case.get("index"), case["label"], reference, float(PER_JOB),
                       job_id=case.get("job_id"), expected_prompt=prompt)
        return {**case, **row}

    save()
    cursor = 0
    pending = {}
    halted = False
    with ThreadPoolExecutor(max_workers=3) as executor:
        while cursor < len(cases) or pending:
            while (not halted and cursor < len(cases) and len(pending) < 3
                   and charged + PER_JOB * (len(pending) + 1) <= cap):
                pending[executor.submit(evaluate, cases[cursor])] = cursor
                cursor += 1
            if not pending:
                break
            done, _ = wait(pending, return_when=FIRST_COMPLETED)
            for future in done:
                number = pending.pop(future)
                try:
                    row = future.result()
                except Exception as error:
                    row = {**cases[number], "scorable": False, "error": type(error).__name__}
                estimate = row.get("metrics", {}).get("estimated_cost_usd")
                charged += Decimal(str(estimate)) if estimate is not None else PER_JOB
                rows[number] = row
                halted |= bool(row.get("error") in {"openai_key_missing", "fixture_clock_or_budget_configuration_mismatch"}
                               or (row.get("prompt_version") and row["prompt_version"] != prompt))
                print(f"{len(rows)}/{len(cases)} settled, charged USD {charged:.4f}", flush=True)
            save()
    status = "complete" if len(rows) == len(cases) else "configuration_blocker" if halted else "budget_stop"
    print(json.dumps(save()["scores"], indent=2))
    if status != "complete":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
