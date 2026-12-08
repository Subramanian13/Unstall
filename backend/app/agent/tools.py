import copy
import hashlib
import json
from datetime import datetime, timedelta
from uuid import UUID

from jsonschema import Draft202012Validator, FormatChecker

from backend.app.schemas.evidence import Evidence

READ_TOOLS = {
    "recruitment": ("list_jobs", "get_job", "get_pipeline", "get_candidate", "get_activities", "get_tasks"),
    "communication": ("search_emails", "get_email_thread"),
    "calendar": ("list_interviews", "get_interview", "get_availability"),
    "knowledge": ("get_client_policy", "get_agency_policy", "search_playbooks"),
}
TOOL_SERVER = {tool: server for server, tools in READ_TOOLS.items() for tool in tools if tool != "list_jobs"}
JOB_TOOLS = {"get_job", "get_pipeline", "get_activities", "get_tasks", "list_interviews", "search_emails"}
RELATED = {
    "get_candidate": ("candidate_id", {"applications"}),
    "get_email_thread": ("thread_id", {"communication_messages", "communication_threads"}),
    "get_interview": ("interview_id", {"interviews"}),
    "get_availability": ("recruiter_id", {"jobs", "interviews"}),
    "get_client_policy": ("company_id", {"jobs"}),
}
PAGE_SIZE = 10


def record_kind(entry: dict) -> str:
    parts = entry["evidence_id"].split(":")
    return parts[1] if len(parts) == 3 else ""


def related_ids(state: dict, field: str, kinds: set[str]) -> set[str]:
    found = set()
    for item in state["evidence"]:
        evidence = item["evidence"]
        kind = record_kind(evidence)
        if kind in kinds:
            value = evidence["content"].get(field)
            if kind in {"interviews", "communication_threads"} and field in {"interview_id", "thread_id"}:
                value = evidence["record_id"]
            if isinstance(value, str):
                found.add(value)
    return found


def function_specs(catalog: list[dict]) -> list[dict]:
    exposed = []
    for item in catalog:
        name = item["name"]
        if name not in TOOL_SERVER:
            continue
        schema = copy.deepcopy(item["inputSchema"])
        if name in JOB_TOOLS:
            schema["properties"].pop("job_id", None)
            schema["required"] = [key for key in schema.get("required", []) if key != "job_id"]
        if "limit" in schema["properties"]:
            schema["properties"]["limit"].update(maximum=PAGE_SIZE, default=PAGE_SIZE)
        schema["properties"].pop("sandbox_execution_id", None)
        schema["additionalProperties"] = False
        exposed.append({
            "type": "function",
            "function": {"name": name, "parameters": schema, "description": item["description"]},
        })
    return exposed


def authorize(state: dict, name: str, raw: dict) -> dict:
    if name not in TOOL_SERVER or not isinstance(raw, dict):
        raise ValueError("tool_not_allowed")
    schema = next((item["inputSchema"] for item in state["catalog"] if item["name"] == name), None)
    if schema is None:
        raise ValueError("tool_not_discovered")
    if "sandbox_execution_id" in raw:
        raise ValueError("verifier_only_argument")
    arguments = dict(raw)
    if name in JOB_TOOLS:
        if "job_id" in arguments and arguments["job_id"] != state["job_id"]:
            raise ValueError("job_scope_denied")
        arguments["job_id"] = state["job_id"]
    if "limit" in schema["properties"]:
        arguments.setdefault("limit", PAGE_SIZE)
        arguments.setdefault("offset", 0)
        if type(arguments["limit"]) is not int or arguments["limit"] > PAGE_SIZE:
            raise ValueError("invalid_page_limit")
    if set(arguments) - schema["properties"].keys():
        raise ValueError("unknown_argument")
    if not Draft202012Validator(schema, format_checker=FormatChecker()).is_valid(arguments):
        raise ValueError("invalid_arguments")
    if name in RELATED:
        field, kinds = RELATED[name]
        if arguments[field] not in related_ids(state, field, kinds):
            raise ValueError("related_record_required")
    if name == "get_availability":
        start, end = (datetime.fromisoformat(arguments[key]) for key in ("starts_at", "ends_at"))
        reference = datetime.fromisoformat(state["reference_time"])
        if not reference - timedelta(days=14) <= start < end <= reference + timedelta(days=14):
            raise ValueError("calendar_window_out_of_scope")
        if end - start > timedelta(days=7):
            raise ValueError("calendar_window_too_long")
    if isinstance(arguments.get("query"), str):
        arguments["query"] = arguments["query"].strip()
        if not arguments["query"]:
            raise ValueError("invalid_arguments")
    elif name == "search_emails":
        arguments.pop("query", None)
    return arguments


def fingerprint(name: str, arguments: dict) -> str:
    normalized = {**arguments}
    if "query" in normalized:
        normalized["query"] = normalized["query"].lower()
    if name == "get_pipeline":
        normalized.setdefault("view", "applications")
    return hashlib.sha256(json.dumps([name, normalized], sort_keys=True).encode()).hexdigest()


def verify_returned_scope(state: dict, name: str, args: dict, evidence: list[Evidence]) -> list[Evidence]:
    """Accept only the record families and relations promised by each remote tool."""
    allowed = {
        "get_job": {"jobs"}, "get_pipeline": {"applications", "application_stage_history"},
        "get_candidate": {"candidates"}, "get_activities": {"activities"}, "get_tasks": {"tasks"},
        "search_emails": {"communication_messages"},
        "get_email_thread": {"communication_threads", "communication_messages"},
        "list_interviews": {"interviews"}, "get_interview": {"interviews"},
        "get_availability": {"availability"}, "get_client_policy": {"client_policies"},
        "get_agency_policy": {"agency_policies"}, "search_playbooks": {"recovery_playbooks"},
    }[name]
    job = state["job_id"]
    if any(
        row.evidence_id != f"{row.source_system}:{record_kind(row.model_dump())}:{row.record_id}"
        or record_kind(row.model_dump()) not in allowed
        or ("job_id" in row.content and row.content["job_id"] != job)
        for row in evidence
    ):
        raise ValueError("invalid_evidence_scope")

    if name == "get_job" and any(str(row.record_id) != job for row in evidence):
        raise ValueError("invalid_evidence_scope")

    if name in {"get_activities", "get_tasks"} and any(row.content.get("job_id") != job for row in evidence):
        raise ValueError("invalid_evidence_scope")
    if name == "get_pipeline" and args.get("view", "applications") == "applications" and any(
        record_kind(row.model_dump()) != "applications" or row.content.get("job_id") != job
        for row in evidence
    ):
        raise ValueError("invalid_evidence_scope")

    if name in {"get_interview", "get_candidate"}:
        key = "interview_id" if name == "get_interview" else "candidate_id"
        if any(row.record_id != UUID(args[key]) for row in evidence):
            raise ValueError("invalid_evidence_scope")

    if name in {"get_client_policy", "get_availability"}:
        field = "company_id" if name == "get_client_policy" else "recruiter_id"
        if any(row.content.get(field) != args[field] for row in evidence):
            raise ValueError("invalid_evidence_scope")

    if name == "get_email_thread" and evidence:
        header, *messages = evidence
        if (record_kind(header.model_dump()) != "communication_threads"
                or str(header.record_id) != args["thread_id"] or header.content.get("job_id") != job
                or any(row.content.get("thread_id") != args["thread_id"] for row in messages)):
            raise ValueError("invalid_evidence_scope")
    return [row for row in evidence if row.content.get("state") != "draft"]
