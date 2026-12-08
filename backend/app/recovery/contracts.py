from datetime import timedelta
from uuid import UUID, uuid5

from backend.app.recovery.policy import EMAIL, EXTERNAL, canonical_hash, decide, duplicates, rules_for, words
from backend.app.schemas.recovery import (
    ActionDependency, ActionPrecondition, ActionSuccessCriterion, ApprovalRequirement, EmailPayload,
    NotePayload, RecoveryAction, RecoveryVerificationPlan, ReviewPayload, TaskPayload, VerificationPayload,
)

OUTCOMES = {
    "client_feedback_delay": ("get_pipeline", "Record substantive feedback on the affected application.", "client feedback"),
    "candidate_followup_delay": ("search_emails", "Record a reply or completed promised follow-up for the same candidate.", "candidate follow-up"),
    "interview_scheduling_delay": ("list_interviews", "Record a confirmed interview time for the affected application.", "interview availability"),
    "offer_approval_delay": ("get_pipeline", "Record an authorized decision on the outstanding terms approval.", "outstanding approval"),
    "requirements_conflict": ("get_job", "Record agreed requirements that resolve the documented discrepancy.", "job requirements"),
    "missed_recruiter_commitment": ("get_tasks", "Record completion of the specific outstanding commitment.", "recruiter commitment"),
    "no_confirmed_blocker": ("get_job", "Obtain a human assessment of whether a blocker is supported.", "evidence for review"),
}


def dependency_order(proposals):
    size = len(proposals)
    edges = {}
    for index, item in enumerate(proposals):
        if len(item.depends_on) != len(set(item.depends_on)) or any(
            dependency < 0 or dependency >= size or dependency == index for dependency in item.depends_on
        ):
            raise ValueError("invalid_dependencies")
        edges[index] = set(item.depends_on)
    order = []
    while edges:
        ready = [index for index, predecessors in edges.items() if not predecessors]
        if not ready:
            raise ValueError("cyclic_dependencies")
        order.extend(ready)
        for index in ready:
            del edges[index]
        for predecessors in edges.values():
            predecessors.difference_update(ready)
    return order


def action_binding(kind, actor, target, payload, evidence, dependencies, due_at, finding_id):
    return canonical_hash({
        "schema": "recovery-action-v1", "type": kind, "actor": str(actor), "target": str(target),
        "payload": payload.model_dump(mode="json"), "evidence": [ref.model_dump(mode="json") for ref in evidence],
        "dependencies": [str(item.action_id) for item in dependencies], "due_at": due_at.isoformat(),
        "finding_id": str(finding_id),
    })


def binding_for(action):
    return action_binding(action.action_type, action.responsible_actor_id, action.intended_target_id, action.payload,
                          action.evidence, action.dependencies, action.due_at, action.finding_ids[0])


def prerequisite(action_type, finding_ids, target, predecessor_type, predecessor_findings,
                 predecessor_target, predecessor_audience):
    if not set(finding_ids) & set(predecessor_findings):
        return False
    if action_type == "SCHEDULE_VERIFICATION":
        return predecessor_type in {
            "CREATE_INTERNAL_TASK", "CREATE_INTERNAL_NOTE", "SEND_CLIENT_EMAIL", "SEND_CANDIDATE_EMAIL",
        }
    return (action_type in {"SEND_CLIENT_EMAIL", "SEND_CANDIDATE_EMAIL"}
            and predecessor_type == "PREPARE_EMAIL_DRAFT" and predecessor_target == target
            and predecessor_audience == ("client" if action_type == "SEND_CLIENT_EMAIL" else "candidate"))


def dependency_justified(action_type, finding_ids, target, predecessor):
    return prerequisite(action_type, finding_ids, target, predecessor.action_type, predecessor.finding_ids,
                        getattr(predecessor, "intended_target_id", None),
                        getattr(getattr(predecessor, "payload", None), "audience", None))


def repair_dependencies(proposal, owner):
    """Repair a well-formed model DAG using the same prerequisites as runtime."""
    try:
        dependency_order(proposal.actions)
    except ValueError:
        # Ambiguous indices and cycles require the existing bounded regeneration.
        return proposal, []
    actions, repairs = [], []
    for index, action in enumerate(proposal.actions):
        links = []
        for link in action.depends_on:
            predecessor = proposal.actions[link]
            if prerequisite(action.action_type, [action.finding_id], action.target_id or owner,
                            predecessor.action_type, [predecessor.finding_id],
                            predecessor.target_id or owner, predecessor.audience):
                links.append(link)
            else:
                repairs.append({"action_index": index, "prerequisite_index": link,
                                "reason": "dependency_has_no_verified_prerequisite"})
        actions.append(action.model_copy(update={"depends_on": links}))
    return proposal.model_copy(update={"actions": actions}), repairs


def compile_actions(proposal, *, plan_id, version, tenant, job, eligibility, context, settings, now, reference):
    eligible = {item.finding_id: item for item in eligibility}
    actions, decisions, verification, errors = {}, [], {}, []
    version_id = uuid5(plan_id, f"v{version}")
    company = context["company_id"]
    owner = UUID(context["recruiter_id"])
    agency_rule, client_rule, _, _ = rules_for(str(tenant), company, settings)
    rules = [rule for rule in (agency_rule, client_rule) if rule]
    expiry = now + timedelta(hours=min((rule.plan_hours for rule in rules), default=1))
    if context.get("evidence_expires"):
        expiry = min(expiry, context["evidence_expires"])
    due = min(expiry, now + timedelta(hours=min((rule.action_hours for rule in rules), default=1)))
    verify_by = now + timedelta(hours=min((rule.verification_hours for rule in rules), default=1))
    try:
        order = dependency_order(proposal.actions)
    except ValueError as error:
        return [], [], [], [str(error)], expiry
    seen = set()
    for index in order:
        item = proposal.actions[index]
        finding = eligible.get(item.finding_id)
        if finding is None or finding.category not in OUTCOMES:
            errors.append("unsupported_finding_reference")
            continue
        if any(dependency not in actions for dependency in item.depends_on):
            errors.append("dependency_not_authorized")
            continue
        source, observation, topic = OUTCOMES[finding.category]
        condition = RecoveryVerificationPlan(
            finding_id=finding.finding_id, source=source, required_observation=observation,
            reference_time=reference, deadline=verify_by,
            escalation_condition="Refer to the assigned human owner if the observation remains absent after both checks.",
        )
        kind, target, valid = item.action_type, item.target_id or owner, True
        if any(not dependency_justified(kind, [finding.finding_id], target, actions[i]) for i in item.depends_on):
            errors.append("dependency_has_no_verified_prerequisite")
            continue
        if kind in EXTERNAL:
            audience = item.audience if kind == "PREPARE_EMAIL_DRAFT" else (
                "client" if kind == "SEND_CLIENT_EMAIL" else "candidate"
            )
            if audience is None or (item.audience is not None and item.audience != audience):
                errors.append("invalid_communication_audience")
                continue
            candidate = context["recipients"].get(str(target))
            appropriate = ((audience == "client" and finding.category not in {"candidate_followup_delay", "missed_recruiter_commitment"})
                           or (audience == "candidate" and finding.category == "candidate_followup_delay"
                               and str(target) in context.get("candidate_targets", {}).get(str(finding.finding_id), [])))
            valid = bool(candidate and candidate["audience"] == audience and EMAIL.fullmatch(candidate["email"])
                         and appropriate)
            if not valid:
                decision = decide(settings=settings, tenant=str(tenant), company=company, action_type=kind,
                                  actor_can_plan=True, eligibility=finding, current=context["current"],
                                  target_valid=False, duplicate=None, due_at=due, now=now)
                decisions.append(decision)
                errors.append("invalid_communication_recipient")
                continue
            # Approved factual templates contain no private evidence excerpts, names, or model-generated promises.
            request = "Could you share an update on the next step?" if audience == "candidate" else (
                f"Could you share the current status of {topic}, and let us know who can confirm the next step?"
            )
            payload = EmailPayload(audience=audience, recipient_record_id=target, recipient=candidate["email"],
                                   subject="Recruitment follow-up", body=f"Hello,\n\n{request}\n\nThank you.")
        elif kind == "CREATE_INTERNAL_TASK":
            payload = TaskPayload(assignee_id=target, title=f"Follow up on {topic}")
            valid = target == owner
        elif kind == "CREATE_INTERNAL_NOTE":
            payload = NotePayload(body=f"Recovery planning identified an operational issue concerning {topic}. See linked evidence.")
            valid = target == owner
        elif kind == "SCHEDULE_VERIFICATION":
            payload = VerificationPayload(condition=condition)
            valid = target == owner
        else:
            payload = ReviewPayload(question=f"Can the assigned owner confirm {topic} and supply dated supporting evidence?")
            valid = target == owner

        recipients = [payload.recipient] if isinstance(payload, EmailPayload) else []
        fingerprint = canonical_hash([str(tenant), str(job), kind, str(target), finding.category, recipients])
        duplicate = duplicates(kind, getattr(payload, "title", None), context["tasks"], fingerprint,
                               context["active_fingerprints"] | seen)
        if isinstance(payload, EmailPayload) and any(
            row["content"].get("state") == "historical_outbound"
            and row["content"].get("recipient") == payload.recipient
            and words(row["content"].get("body", "")) == words(payload.body)
            for row in context.get("messages", [])
        ):
            duplicate = "exact_duplicate_prior_communication"
        action_current = context["current"] and finding.finding_id not in context.get("changed_findings", set())
        decision = decide(settings=settings, tenant=str(tenant), company=company, action_type=kind,
                          actor_can_plan=True, eligibility=finding, current=action_current, target_valid=valid,
                          duplicate=duplicate, due_at=due, now=now)
        decisions.append(decision)
        if decision.outcome in {"denied", "requires_review"}:
            continue
        seen.add(fingerprint)
        action_id = uuid5(version_id, fingerprint)
        dependencies = [ActionDependency(action_id=actions[i].id) for i in item.depends_on]
        required = decision.outcome == "approval_required"
        preconditions = ["active_job", "target_still_authorized", "no_duplicate_intervention"]
        if kind != "REQUEST_HUMAN_REVIEW":
            preconditions.append("finding_still_actionable")
        if required:
            preconditions.append("approval_is_current")
        evidence = finding.evidence or context["job_evidence"]
        actions[index] = RecoveryAction(
            id=action_id, action_type=kind, responsible_actor_id=owner, intended_target_id=target, payload=payload,
            finding_ids=[finding.finding_id], evidence=evidence, dependencies=dependencies, due_at=due,
            preconditions=[ActionPrecondition(kind=value, satisfied_as_of=None if value == "approval_is_current" else now)
                           for value in preconditions],
            approval=ApprovalRequirement(required=required, reasons=decision.reasons), policy=decision,
            payload_hash=action_binding(kind, owner, target, payload, evidence, dependencies, due, finding.finding_id),
            fingerprint=fingerprint, idempotency_key=uuid5(action_id, "execution-v1"),
            success=ActionSuccessCriterion(action_completion="Planned operation is confirmed in the relevant source.",
                                            operational_outcome=observation),
            failure_handling="Keep the blocker unresolved and refer it to its human owner.",
        )
        if finding.outcome == "actionable":
            verification[finding.finding_id] = condition
    return list(actions.values()), decisions, list(verification.values()), errors, due if actions else expiry
