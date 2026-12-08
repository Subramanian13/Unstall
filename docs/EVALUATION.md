# Evaluation

## Investigation benchmark

The development fixture covers 24 jobs across three fictional agencies. It includes client feedback, candidate follow-up, scheduling, offer approval, requirements conflicts, missed commitments, healthy and paused jobs, and conflicting evidence. The historical held-out run scored 30 different synthetic job cases. Labels and case manifests are available offline in [evals](../evals). Runtime services cannot read them from their images.

A true positive is a predicted blocker category matching a labeled category for the same job. Micro precision is TP/(TP+FP), recall is TP/(TP+FN), and F1 is their harmonic mean. Counts are category instances, so a job can contribute multiple instances. Evidence-support review separately checked whether each material claim was supported by the cited, dated records. The review was independent of category matching and used no model judge. It was performed by the implementation assistant, without external human adjudication.

| Historical run | Jobs | TP / FP / FN | Micro precision | Recall | Micro F1 | Supported / predicted | Supported / expected |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| V1 development | 24 | 5 / 0 / 15 | 100% | 25.0% | 0.400 | 4/5 | 4/20 |
| V2 development | 24 | 8 / 0 / 12 | 100% | 40.0% | 0.571 | 7/8 | 7/20 |
| V3 development | 24 | 17 / 0 / 3 | 100% | 85.0% | 0.919 | 14/17 | 14/20 |
| V3 historical held-out | 30 | 11 / 0 / 5 | 100% | 68.75% | 0.815 | 7/11 | 7/16 |

[Published runtime aggregates](../data/evaluation_summary.json)

V3's development gains came from better evidence retrieval and reinvestigation for client feedback, interview scheduling, role requirements and recruiter commitments. It still missed all three labeled development candidate follow-ups. There were no category false positives on the two labeled healthy development jobs or four historical healthy jobs. Recognition of healthy state on the held-out set was 3/4.

The evidence-support target of 95% was missed. V3's development cases included three nonreceipt reports that predated the commitment deadline. Historical held-out evidence support was 7/11, including chronology ambiguity and a missing corroborating requirements message. Later work tightened chronology and eligibility, retraced commitments and classified operational prerequisites before policy compilation. The inspected held-out cases now serve as regressions. The current system has no new untouched held-out score. These small single-run fixtures provide no production accuracy estimate.

## Recovery and reliability

A historical planning batch recorded 12 policy-matching actions and seven verification conditions across seven confirmed findings. A cross-blocker dependency still required repair. In a subsequent live execution comparison, one of three cases with interventions needed operator plan revision after the model repeated an unsupported dependency. Scripted workflow cases exercised approved fictional delivery and resolution, an independently verified recruiter commitment, two blockers verified separately, a persistent no-response outcome and a healthy abstention. A paused fixture was rejected by fresh preflight.

Single-node tests covered an expired or superseded exact-payload approval, duplicate dispatch, pre-call failure, a timeout after commit, a deliberately exited worker child, and Redis restart. Evidence or audit receipts were reloaded when possible after interruption. The observed cases are fault-specific. [Security](SECURITY.md)

## Conversational evaluation

Earlier no-key browser tests ran real PostgreSQL, MCP, workers and the approval registry with a scripted model. They exercised contextual references, exact approval, saved conversation reload, an unresolved no-response branch, and durable proactive notifications. A separate live smoke run traversed read-only explanation, contextual investigation and recovery with approval. Initial attempts exposed unsynchronized worker/API versions and a transport disconnect before successful rerun.

The later walkthrough found that “Take care of this issue and keep me updated” could return advice without offering confirmation. The explicit one-job recovery request selected the workflow. In the all-live planning attempt the planner selected a recruiter task, a scheduled check and an email **draft** requiring approval. That branch had no send. The complete browser rehearsal and recorded take used live chat with a prepared investigation and plan, independent exact-payload approval, a real sandbox execution and a separately simulated client response. The original blocker was verified resolved while the position remained open. The prepared plan improves demo repeatability while leaving live planning variability visible in evaluation.

Estimated usage for the later walkthrough rehearsals was $0.056152 across metered attempts, with an unmetered interruption reserved separately. The final recording used four live chat turns and an estimated $0.00972825. These are provider-token estimates, not invoiced costs. No paid calls were made in release validation.

## Reproduction

Run the deterministic checks in the [README](../README.md#getting-started). The frontend browser source contains four Operations Console scenarios and two chat scenarios. Use a fresh isolated demo, point Playwright at it, and keep generated credentials out of the repository.

```sh
OPENAI_API_KEY='' UNSTALL_CHAT_TEST_MODEL=1 sh scripts/demo_compose.sh start
UNSTALL_UI_URL=http://127.0.0.1:18605 UNSTALL_TEST_ENV_FILE="$PWD/.env" \
  npm --prefix frontend run e2e -- chat.spec.ts
```

Run `workflow.spec.ts` against a separate fresh demo volume before mixing it with the chat workflows. The legacy manager journey asserts the untouched opening state, and the chat journeys can stage findings or advance scheduled work. Provision a Meridian approver when exercising multiple demo agencies.

The gated execution and historical demo pytest suites require their respective `UNSTALL_EXECUTION_E2E=1` and `UNSTALL_SLICE5_DEMO_TEST=1` flags in isolated test invocations. Execution faults also require `UNSTALL_TEST_FAULTS=1` on the disposable services. Tests are mounted from the checkout because runtime images omit offline labels and test source. The Redis recovery script expects an isolated `unstall-execution-*` project.

The evaluation runners use the historical cases and score definitions. A provider-backed evaluation needs a live key and its own budget. Existing metrics do not imply a new paid rerun.
