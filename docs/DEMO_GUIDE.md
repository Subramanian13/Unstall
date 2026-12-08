# Demo guide

This walkthrough uses a fictional Copperbyte Talent job at Glassfern Systems. It demonstrates how an interview feedback delay can be investigated, addressed with approval, and verified. The preparation step uses a scripted review and plan. You can choose live conversational reasoning or the explicit no-key scripted test model.

## Start a disposable demo

If you have not created local credentials, run `uv sync --locked --python 3.12` and `uv run --locked python -m scripts.init_env` from the checkout root. Provision the independent Copperbyte approver once.

```sh
uv run --locked python -m scripts.recovery_approver copperbyte-staffing
sh scripts/demo_compose.sh start
```

Live conversation requires a locally configured OpenAI key. For a no-spend run, start the separate demo with:

```sh
OPENAI_API_KEY='' UNSTALL_CHAT_TEST_MODEL=1 sh scripts/demo_compose.sh start
```

Open [the demo chat](http://127.0.0.1:18605/chat). The isolated REST API is on port 18600. Use the Copperbyte operator with a separate browser context for the independent approver. The credentials are stored in the ignored `.env`. On macOS this copies the chosen credential directly to the clipboard. Change `UNSTALL_LOCAL_ROLE` to `recovery-approver` for the approver tab.

```sh
UNSTALL_LOCAL_ROLE=operator python3 -c '
import json, os
from pathlib import Path
line = next(s for s in Path(".env").read_text().splitlines() if s.startswith("UNSTALL_CREDENTIALS="))
rows = json.loads(line.split("=", 1)[1].strip(chr(39)))
print(next(row["token"] for row in rows if row["agency"] == "copperbyte-staffing"
           and row["name"] == os.environ["UNSTALL_LOCAL_ROLE"]), end="")
' | pbcopy
```

Paste the credential into **Sandbox credential** and select **Connect**. On other platforms use the local clipboard equivalent. The credential stays in the current tab's memory.

## Complete the feedback recovery

1. As the operator, open **Sandbox controls**, select **Client feedback recovery**, then click **Prepare scripted scenario**. The fixture sets up the overdue feedback finding, recruiter task, and exact reminder awaiting approval. Start from a fresh seed with no prior execution for the plan.
2. Return to chat and start a new conversation. Ask **“Which recruitment jobs need my attention today?”** Then ask **“Why is the Cloud FinOps Analyst role stuck?”** On the live path, read the explanation and expand **Supporting records**. In the no-key path, if there is no individual review attachment, ask **“Investigate the first one.”** and confirm **Review job** to retrieve the prepared review.
3. Ask **“Start permitted recovery for the Cloud FinOps Analyst feedback delay and check whether the client responds.”** and confirm **Start permitted recovery**. The deterministic chat test model uses **“Take care of it.”** for this step.
4. In the separate approver tab, open **Approvals**. Review the immutable fictional recipient, subject and body. Select **Approve reminder** and confirm it. Return to the original conversation and wait for the sandbox delivery receipt and **Next check**.
5. Open **Sandbox controls** in the execution card. Select the scheduled feedback finding and **Client feedback received**. Click **Record fictional response**, then **Advance clock and queue checks** once, then **Return to conversation**.
6. Wait for the proactive verified update before sending another message. In live mode ask **“Does the original feedback issue still need my attention? What changed?”** The execution should show **Verified resolved** for that blocker. The position remains open.

The simulator records external observations; it is not controlled by the conversational model. Verification checks for new evidence tied to the original issue. The recorded walkthrough used this prepared plan, live conversational language and tool selection, an independent approval, and simulated delivery and response. A separate live planning run produced a draft instead of an authorized send. [Evaluation](EVALUATION.md)

Stop the demo with `sh scripts/demo_compose.sh stop`. If you intentionally want to discard only the dedicated demo volume, use `sh scripts/demo_compose.sh reset --delete-demo-data`. Keep the primary workspace outside this reset.
