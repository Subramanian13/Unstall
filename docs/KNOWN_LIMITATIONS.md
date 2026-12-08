# Known limitations

- All recruiting records and external observations are synthetic. There is no Recruiterflow API integration or real email transport. A verified feedback blocker can coexist with an open position.
- Historical results come from small synthetic benchmarks and scenario runs. Category precision is label agreement, while the separate evidence review showed materially weaker grounding. Previously inspected held-out cases now serve as regressions.
- Evidence rules can miss paraphrases or abstain when chronology, corroboration, or source consistency is weak. A validated issue category does not establish every causal explanation about a job.
- Live recovery phrasing and planning vary. Broad requests can produce advice. The all-live planning attempt produced a draft; the recorded send used the prepared sandbox recovery plan.
- Conversations use a bounded context window and confirm one job at a time. Credentials stay in tab memory, and operators reconnect after a refresh. Independent approvers can review an exact request without seeing another actor's conversation.
- An interrupted active chat turn can be marked interrupted after its lease expires. Check persisted state before submitting new work. Worker and broker recovery were observed in specific single-node fault tests, with at-least-once transport and separate idempotency checks.
- Verification depends on available data and can remain unresolved or unconfirmed. Certain demo outcomes require separately simulated observations.
- Loopback HTTP, static sandbox credentials, application-level tenant enforcement and single-node services are development choices. Production identity, transport security, retention and availability require a separate deployment design.
