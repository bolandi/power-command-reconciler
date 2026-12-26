import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, TypeAdapter, ValidationError

from .domain.records import (
    CommandRecord,
    EventRecord,
    Id,
    MeasurementRecord,
    Outcome,
    Record,
    RecordOutcome,
    RecordSet,
    Timestamp,
)


class ScenarioError(ValueError):
    pass


class ScenarioSite(BaseModel):
    site_id: Id
    baseline_power_kw: float | None = Field(default=None, allow_inf_nan=False)


class Scenario(BaseModel):
    """The input file: one site, its records and the time `as_of`."""

    as_of: Timestamp
    site: ScenarioSite
    records: RecordSet

    @classmethod
    def load(cls, path: Path) -> "Scenario":
        try:
            raw = json.loads(path.read_text("utf-8"))
            if not isinstance(raw, dict):
                raise ScenarioError("it must be a JSON object")
            return cls.model_validate({**raw, "records": parse_records(raw)})
        except (OSError, ValueError) as e:
            raise ScenarioError(f"{path}: {e}") from e


def parse_records(raw: dict[str, Any]) -> RecordSet:
    """Validate each record separately, so one error does not affect others."""
    malformed: list[RecordOutcome] = []

    def read[R: Record](section: str, record_type: type[R]) -> list[R]:
        items = raw.get(section, [])
        if not isinstance(items, list):
            raise ScenarioError(f"{section} must be a list")
        records = []
        for item in items:
            try:
                records.append(record_type.model_validate(item))
            except ValidationError as e:
                malformed.append(_malformed(record_type, item, e))
        return records

    return RecordSet(
        commands=read("command_requests", CommandRecord),
        events=read("controller_events", EventRecord),
        measurements=read("telemetry_measurements", MeasurementRecord),
        malformed=malformed,
    )


def _malformed(
    record_type: type[Record], item: Any, error: ValidationError
) -> RecordOutcome:
    fields = item if isinstance(item, dict) else {}
    try:
        received_at = TypeAdapter(Timestamp).validate_python(
            fields.get("received_at")
        )
    except ValidationError:
        received_at = None
    id_field = str(record_type.model_fields["id"].alias)
    return RecordOutcome(
        kind=record_type.kind,
        record_id=str(fields.get(id_field, "(no id)")),
        received_at=received_at,
        outcome=Outcome.MALFORMED,
        reason="; ".join(
            f"{'.'.join(map(str, e['loc'])) or 'record'}: {e['msg']}"
            for e in error.errors()
        ),
    )
