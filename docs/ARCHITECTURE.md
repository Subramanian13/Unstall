# Architecture

Unstall opens in React chat and keeps approvals, follow-ups and the Operations Console accessible from the same application. FastAPI checks the bearer principal and agency on each resource. PostgreSQL is the source of truth for messages, proposals, job evidence and the state of recovery.

```mermaid
flowchart LR
    UI["React chat and approvals"] --> API["FastAPI"]
    API --> PG[("PostgreSQL")]
    API --> A["Exact-payload approval registry"]
    A --> PG
    B["Celery Beat"] --> D["Dispatcher leases due SQL work"]
    PG --> D --> R[("Redis")] --> W["Celery worker"]
    W --> C["LangGraph conversational orchestrator"]
    C --> X["Scoped read tools and one-job proposals"]
    X --> PG
    W --> I["Confirmed investigation and recovery planning"]
    I --> M["Recruitment, communication, calendar, knowledge MCP"]
    I --> P["Deterministic policy checks"]
    W --> E["Execution preflight, effects and verification"]
    P --> E
    A --> E
    E --> M
    E --> PG
    PG --> N["Verification notices and progress snapshots"]
    N --> API
```

## Conversation and evidence

- Chat is actor-owned within a tenant. A request ID deduplicates submission. The bounded LangGraph loop receives a recent context window and chooses among four typed business tools. Results carry server-generated attachments. Streaming publishes sanitized previews, while the final answer and cards are persisted. Snapshot polling recovers missed stream events and delivers background notices.
- The conversational graph reads current workspace summaries and can propose a review, plan or recovery for one known job. An authenticated operator must confirm the stored proposal. The worker rechecks the actor and target. The model cannot approve a request, invoke the simulator, or call a write tool.
- The investigation graph loads typed job evidence and can select scoped MCP reads with a reader credential. Evidence snapshots feed temporal and relationship checks. Deterministic validators reject missing corroboration, unsupported claims and contradictions. Job checkpoints in PostgreSQL allow a bounded resume. The investigation can abstain.
- Recovery planning uses current read context and eligible findings. The proposal uses a closed action schema. Deterministic compilation checks typed recipients, operational dependencies, policy and verification requirements. A plan revision has its own immutable version and approval requirements.

## Approval, execution and verification

An approval binds the tenant, active plan version, action and canonical payload hash. The registry requires a separate permitted approver and checks freshness and version. Execution is separately initiated for an expected version. SQL stores action runs, receipts, and pending work. Preflight rechecks authority, scope, job state, policy, approval and prerequisites immediately before an effect.

Celery Beat starts dispatch ticks. The dispatcher leases SQL work and publishes identifiers through Redis. Celery workers reload the scoped records. Local MCP effects are restricted to supported operations and use audited, idempotent writers. Fictional delivery is recorded as a sandbox receipt. Leases let the dispatcher recover interrupted transport and workers reconcile durable receipts before repeating an effect.

A scheduled check retrieves matching, fresh evidence for the original finding. Delivery alone supplies no resolution evidence. A linked conversation gets a deterministic notice for resolved, unresolved or unconfirmed verification, with deduplication by the persisted check. A separate local development simulator supplies fictional external observations to the verification engine.

## Boundaries and tradeoffs

Four local MCP servers expose 18 typed tools across recruitment, communication, calendar and knowledge. Investigation and planning operate with reader credentials. Fixed worker operations use a separate scoped identity. Raw benchmark labels and private artifacts stay outside runtime images.

PostgreSQL keeps the durable schedule separate from broker transport, at the cost of running a database, Redis, a dispatcher and workers together. Evidence-first validation favors abstention when corroboration is weak. Tests target the implemented failure paths on single-node Compose. [Security](SECURITY.md) · [Evaluation](EVALUATION.md) · [Known limitations](KNOWN_LIMITATIONS.md)
