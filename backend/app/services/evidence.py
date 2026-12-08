from pydantic import TypeAdapter

from backend.app.schemas.evidence import Evidence, Source, ToolResult

json_value = TypeAdapter(dict)


def evidence(source: Source, row, fields: tuple[str, ...], timestamp: str = "created_at") -> Evidence:
    values = {field: getattr(row, field) for field in fields}
    return Evidence(
        evidence_id=f"{source}:{row.__tablename__}:{row.id}",
        source_system=source,
        record_id=row.id,
        timestamp=getattr(row, timestamp),
        content=json_value.dump_python(values, mode="json"),
    )


def single(source: Source, row, fields: tuple[str, ...], timestamp: str = "created_at") -> ToolResult:
    if row is None:
        return ToolResult(status="not_found", detail="Record not found")
    return ToolResult(records=[evidence(source, row, fields, timestamp)])


def page(source: Source, rows_and_offset, fields: tuple[str, ...], timestamp: str = "created_at") -> ToolResult:
    rows, next_offset = rows_and_offset
    return ToolResult(
        records=[evidence(source, row, fields, timestamp) for row in rows],
        next_offset=next_offset,
    )
