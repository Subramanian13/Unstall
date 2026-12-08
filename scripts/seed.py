import argparse
import os
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from backend.app.db.session import session
from backend.app.core.identity import fixture_id
from backend.app.models.entities import Base, Message
from backend.app.services.fixtures import REFERENCE_TIME, generate


def main():
    parser = argparse.ArgumentParser(description="Load deterministic synthetic recruitment fixtures.")
    parser.add_argument("--reference", type=datetime.fromisoformat, default=REFERENCE_TIME)
    args = parser.parse_args()
    rows = generate(args.reference)
    if os.getenv("UNSTALL_DEMO_SANDBOX") == "1":
        # Clone only at seed time, preserving baseline and historical benchmark fixtures.
        prefix = "meridian-search/job/5/message"
        by_id = {row["id"]: row for row in rows[Message]}
        promise = by_id[fixture_id(f"{prefix}/1")]
        deadline = promise["created_at"] + timedelta(minutes=30)
        promise["body"] = f"I will send the screening brief by {deadline.isoformat()}."
        by_id[fixture_id(f"{prefix}/2")]["body"] = "I never received the screening brief."
        predeadline = "shiftbridge-contracts/job/7/message"
        early_promise = by_id[fixture_id(f"{predeadline}/1")]
        future_deadline = early_promise["created_at"] + timedelta(hours=2)
        early_promise["body"] = f"I will send the screening brief by {future_deadline.isoformat()}."
        by_id[fixture_id(f"{predeadline}/2")]["body"] = "I never received the screening brief."
    rows_by_table = {model.__table__: records for model, records in rows.items()}
    with session() as db, db.begin():
        for table in Base.metadata.sorted_tables:
            if table in rows_by_table:
                rows = rows_by_table[table]
                db.execute(insert(table).on_conflict_do_nothing(index_elements=["id"]), rows)
                count = len(db.scalars(select(table.c.id).where(table.c.id.in_([row["id"] for row in rows]))).all())
                print(f"{table.name}: {count}")


if __name__ == "__main__":
    main()
