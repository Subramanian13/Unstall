import hashlib
import json
from collections import defaultdict
from datetime import datetime
from uuid import UUID

from backend.app.schemas.evidence import Evidence
from backend.app.schemas.investigation import EvidenceSnapshot


def snapshot(record: Evidence, timestamp: datetime, tool: str, call_id: UUID) -> EvidenceSnapshot:
    canonical = json.dumps(record.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return EvidenceSnapshot(
        evidence=record, snapshot_hash=hashlib.sha256(canonical.encode()).hexdigest(),
        retrieved_at=timestamp, tool=tool, call_id=call_id,
    )


def merge_evidence(existing: list[dict], incoming: list[EvidenceSnapshot]) -> list[dict]:
    tracked = {(row["evidence"]["evidence_id"], row["snapshot_hash"]): row for row in existing}
    for observed in incoming:
        key = (observed.evidence.evidence_id, observed.snapshot_hash)
        tracked.setdefault(key, observed.model_dump(mode="json"))
    return list(tracked.values())


def records_by_type(evidence: list[EvidenceSnapshot]) -> dict[str, list[EvidenceSnapshot]]:
    grouped = defaultdict(list)
    for row in evidence:
        grouped[row.evidence.evidence_id.split(":")[1]].append(row)
    return grouped


def model_evidence(items: list[dict], reference: datetime) -> list[dict]:
    """Keep identifiers and operational fields, without contact details or personal names."""
    excluded = {"email", "name", "sender", "recipient", "actor", "focus"}
    result = []
    for item in items:
        entry = item["evidence"]
        if datetime.fromisoformat(entry["timestamp"]) > reference and entry["source_system"] != "calendar":
            continue
        result.append({
            "evidence_id": entry["evidence_id"], "snapshot_hash": item["snapshot_hash"],
            "record_id": entry["record_id"], "timestamp": entry["timestamp"],
            "content": {key: value[:600] if isinstance(value, str) else value
                        for key, value in entry["content"].items() if key not in excluded},
        })
    return result
