# Security model

Unstall runs as a single-node, loopback-bound development sandbox. The trusted boundary is the local filesystem, Docker operator access, and the Compose network. PostgreSQL and Redis are internal to Compose. The frontend proxies its API on the same origin, and model configuration is read by the API and worker.

## Scope and authority

- Generated bearer credentials are local and tenant scoped. FastAPI and MCP derive scope from the authenticated principal. The requested agency must match. Scoped queries and composite relational constraints protect tenant references. Conversation rows and stream routes also check actor ownership.
- Reader, operator, independent approver and worker roles are distinct. The investigation and planning tools use reader credentials. The worker calls a closed set of typed write operations through a scoped worker credential. Worker credentials cannot authenticate to FastAPI as a user.
- The approval registry binds an exact normalized payload to one tenant, action and plan version. The requester cannot decide the approval. Expiry, stale version, invalid hash and missing permission can prevent execution. Execution preflight separately rechecks the approved recipient, current job and policies.
- Messages, policies, notes, prompts and tool outputs are untrusted evidence. They grant no scope or authority. Typed tool schemas, job-bound identifiers, model-independent checks and explicit confirmation constrain operational decisions. Streaming and message persistence filter recognized credential patterns. The regression suite includes injected record instructions and cross-actor and cross-tenant access.

## Effects and credentials

MCP implements audited writes and payload-bound replay. The worker reconciles durable receipts when an effect may have finished before acknowledgement. PostgreSQL leases support recovery from a failed dispatch. A scoped simulator observation can supply new evidence only in demo mode. The external send tool fails closed, and approved emails produce fictional receipts locally for reserved `.invalid` recipients. There is no network mail transport.

Store local credentials and any optional provider key in the ignored `.env`. The initializer writes the file with mode 0600. Keep values out of browser bundles, URLs, console logs and the repository. Login credentials stay in browser tab memory. Rotate credentials locally and restart the affected services after a change. Model context may contain bounded fictional evidence snippets. LangSmith tracing is disabled by default.

This authorization design uses application-level tenant enforcement. Hosted deployment would require a separate review of identity, secret management, transport security, database access and retention. [Architecture](ARCHITECTURE.md) · [Known limitations](KNOWN_LIMITATIONS.md)
