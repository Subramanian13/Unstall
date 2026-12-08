# Unstall

**An agentic recruitment operations assistant. Investigate stalled jobs, act with approval, and verify what changed.**

Hiring pipelines stall when feedback goes missing, a follow-up slips, or a decision waits on an owner. Unstall reads recruitment records, explains what is holding up a job, and helps the operator move it forward. It records what actually ran and posts the result of a later verification in the original conversation.

Unstall is an independent portfolio project. Its recruiting records and MCP integrations are fictional. It has no affiliation with Recruiterflow and no integration with the Recruiterflow API.

## Product preview

![Unstall explains the Cloud FinOps Analyst feedback delay and displays the supporting records](docs/images/investigation.png)

[Chat landing](docs/images/chat.png) · [Human approval](docs/images/approval.png) · [Scheduled check](docs/images/follow-up.png) · [Verified resolution](docs/images/verified-resolution.png)

## Example workflow

1. Ask which jobs need attention. Unstall retrieves saved findings and indicates review coverage.
2. Ask why **Cloud FinOps Analyst** is stuck. The investigation connects the 48-hour feedback window to a record about outstanding panelist notes.
3. Confirm recovery for the role. In the prepared scenario the plan pairs a recruiter task with a client reminder.
4. An independent approver reviews the exact recipient, subject and body. The worker runs permitted actions and records sandbox delivery.
5. The scheduled check evaluates new evidence. A simulated client reply clears the original blocker and produces a proactive chat update. The role remains open.

The recorded scenario used live conversational reasoning, a prepared sandbox investigation and plan, and independently simulated external communication and response. [Reproduce the demo](docs/DEMO_GUIDE.md)

## Architecture

```mermaid
flowchart TD
    UI["React chat and approval views"] --> API["FastAPI"]
    API --> PG[("PostgreSQL")]
    API --> Approval["Versioned approval registry"]
    Beat["Celery Beat dispatcher"] --> Redis[("Redis broker")]
    PG --> Beat
    Redis --> Worker["Celery workers"]
    Worker --> Chat["Bounded LangGraph chat"]
    Chat --> Reads["Typed tenant-scoped reads and proposals"]
    Worker --> Graphs["Confirmed investigation and planning workflows"]
    Graphs --> MCP["Four sandbox MCP servers"]
    Approval --> Policy["Deterministic policy and execution preflight"]
    Graphs --> Policy
    Worker --> Policy
    Policy --> Effects["Authorized effects and evidence verification"]
    Effects --> MCP
    Effects --> PG
```

LangGraph selects typed tools in chat and across the investigation and planning workflows. PostgreSQL stores conversation turns, plan versions, exact-payload approvals, execution receipts, and scheduled checks. The server rechecks scope, policy, freshness, and approval before effects. Worker retry logic reconciles durable receipts, and completed verification emits a deduplicated notice. [Architecture and tradeoffs](docs/ARCHITECTURE.md) · [Security model](docs/SECURITY.md)

**Stack** · Python, FastAPI, LangChain, LangGraph, OpenAI, FastMCP and LangChain MCP Adapters, SQLAlchemy, Alembic, PostgreSQL, Redis, Celery, React, TypeScript, Vite, TanStack Query, and Docker Compose. Tests use pytest, Vitest, and Playwright.

## Evaluation

| Historical synthetic run | Jobs | Category precision | Recall | Micro F1 | Evidence-supported predictions |
| --- | ---: | ---: | ---: | ---: | ---: |
| V1 development | 24 | 100% | 25.0% | 0.400 | 4/5 |
| V2 development | 24 | 100% | 40.0% | 0.571 | 7/8 |
| V3 development | 24 | 100% | 85.0% | 0.919 | 14/17 |
| V3 historical held-out | 30 | 100% | 68.75% | 0.815 | 7/11 |

Category scores measure agreement with synthetic labels. The separate citation review found weaker evidence support. These are historical snapshots, and the later use of inspected cases as regressions means the current build has no new untouched held-out score. [Methodology, failure cases and live chat validation](docs/EVALUATION.md)

## Getting started

Install Docker with Compose v2 and uv with Python 3.12 support. Run from the checkout root. The initializer creates an owner-only `.env` with random local credentials and refuses to overwrite an existing file. Compose migrates and seeds its own PostgreSQL volume before starting the API, MCP servers, worker, scheduler, and web frontend.

```sh
uv sync --locked --python 3.12
uv run --locked python -m scripts.init_env
uv run --locked python -m scripts.recovery_approver copperbyte-staffing
docker compose up -d --build --wait --wait-timeout 240
```

- **Chat** · [127.0.0.1:8105/chat](http://127.0.0.1:8105/chat)
- **Swagger UI** · [127.0.0.1:8100/docs](http://127.0.0.1:8100/docs)
- **Isolated demo** · [127.0.0.1:18605/chat](http://127.0.0.1:18605/chat) after `sh scripts/demo_compose.sh start`

Sign in with the appropriate local sandbox credential. Live chat, investigation, and recovery planning require `OPENAI_API_KEY` in the local `.env`. Recreate the API and worker after setting it. Without a key, fixture setup, local approvals, execution, and verification work in demo mode. The explicit no-key chat test model supports deterministic browser walkthroughs. [Sign-in and no-spend demo instructions](docs/DEMO_GUIDE.md)

```sh
uv run --locked pytest -q -m 'not integration'
docker compose exec -T api python -m scripts.mcp_smoke
docker compose run --rm --no-deps -v "$PWD:/workspace:ro" -w /workspace api \
  python -m pytest -q -o cache_dir=/tmp/unstall-tests
npm --prefix frontend ci
npm --prefix frontend test
npm --prefix frontend run build
docker compose stop
```

Run integration tests against a disposable local volume. They write fictional records. See [test coverage and isolated workflow commands](docs/EVALUATION.md). Stop the separate demo with `sh scripts/demo_compose.sh stop`.

## Project structure

```text
backend/   FastAPI, agents, MCP services, policy, workflow workers, migrations and tests
frontend/  Chat, Operations Console, typed API client and browser tests
data/      Runtime synthetic fixture inputs and published aggregates
evals/     Offline benchmark cases and labels
scripts/   Bootstrap, demo, and evaluation commands
docs/      Architecture, evaluation, security, demo guide and product captures
```

## Limitations

All external sends and responses are simulated. Candidate selection and hiring decisions are outside the workflow. Language variation can lead to abstention, and live planning can propose a draft where the prepared scenario uses a send. Reliability observations apply to the tested single-node sandbox. [Known limitations](docs/KNOWN_LIMITATIONS.md)

## Author

[Subramanian13](https://github.com/Subramanian13)
