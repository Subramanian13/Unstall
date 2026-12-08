#!/bin/sh
# Run only against a running, isolated synthetic Compose project.
set -eu
project=${1:?Pass an isolated unstall-execution-* Compose project}
case "$project" in
    unstall-execution-*) ;;
    *) echo "An isolated unstall-execution-* Compose project is required." >&2; exit 1 ;;
esac
compose() { docker compose -p "$project" "$@"; }

compose stop redis
trap 'compose start redis >/dev/null' EXIT
work_id=$(compose exec -T api python - <<'PY'
from uuid import uuid4
from backend.app.core.identity import fixture_id
from backend.app.db.session import session
from backend.app.execution import outbox, store
from backend.app.models.entities import ScheduledWork
with session() as db, db.begin():
    row = store.work(store.scoped(db, fixture_id("shiftbridge-contracts")),
                     "monitor", f"broker-restart-test:{uuid4()}", store.now())
    work_id = row.id
next(claim for claim in outbox.claim_due() if claim[1] == str(work_id))
with session() as db:
    row = db.get(ScheduledWork, work_id)
    assert row.status == "published" and row.dispatch_count == 1
print(work_id)
PY
)
compose start redis
compose exec -T api python - "$work_id" <<'PY'
from datetime import timedelta
import sys
from time import sleep
from uuid import UUID
from sqlalchemy import select
from backend.app.db.session import session
from backend.app.execution.store import now
from backend.app.models.entities import ScheduledWork

work_id = UUID(sys.argv[1])
with session() as db, db.begin():
    row = db.scalar(select(ScheduledWork).where(ScheduledWork.id == work_id).with_for_update())
    assert row.status == "published" and row.dispatch_count == 1
    row.lease_until = now() - timedelta(seconds=1)
for _ in range(60):
    with session() as db:
        row = db.get(ScheduledWork, work_id)
        if row.status == "done":
            assert row.dispatch_count == 2 and not row.data["model_enabled"]
            print(f"Redis restart recovered work {work_id} after two claims.")
            break
    sleep(.5)
else:
    raise AssertionError("Stranded work was not recovered")
PY
