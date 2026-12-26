from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Annotated, ClassVar

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    model_validator,
)


def _to_utc(time: datetime) -> datetime:
    try:
        return time.astimezone(UTC)
    except OverflowError as e:
        raise ValueError("the time is out of range") from e


Timestamp = Annotated[AwareDatetime, AfterValidator(_to_utc)]
"""A time with a time zone, converted to UTC."""
Id = Annotated[str, Field(min_length=1)]


def add_seconds(time: datetime, seconds: float) -> datetime:
    """The latest possible time if the sum is beyond it."""
    latest = datetime.max.replace(tzinfo=UTC)
    return time + min(timedelta(seconds=seconds), latest - time)


class Record(BaseModel):
    """One received message. It is never changed.

    Unknown fields are ignored, so a producer can add fields.
    """

    model_config = ConfigDict(frozen=True, extra="ignore")
    kind: ClassVar[str]

    id: Id
    received_at: Timestamp
    """Ingestion time: when the record was first received."""


class CommandRecord(Record):
    """A command as it was sent. Sending it again creates another record."""

    kind = "command"

    id: Id = Field(alias="request_id")
    idempotency_key: Id
    """Identifies the command. It is the same each time the command is sent."""
    replaces_idempotency_key: Id | None = None
    site_id: Id
    controller_id: Id
    target_max_power_kw: float = Field(ge=0, allow_inf_nan=False)
    effective_at: Timestamp
    expires_at: Timestamp
    reason: str | None = None

    @model_validator(mode="after")
    def _ends_after_it_starts(self) -> "CommandRecord":
        if self.expires_at <= self.effective_at:
            raise ValueError("expires_at must be after effective_at")
        return self

    @property
    def content(self) -> tuple[float, datetime, datetime, str]:
        """This must be equal in all records of the same command."""
        return (
            self.target_max_power_kw,
            self.effective_at,
            self.expires_at,
            self.replaces_idempotency_key or "",
        )


class EventRecord(Record):
    """A report of a controller: a step of a command, or its connection."""

    kind = "event"

    id: Id = Field(alias="event_id")
    event_time: Timestamp = Field(alias="occurred_at")
    event_type: Id
    controller_id: Id
    command_ref: Id | None = None
    """The idempotency key of the command."""


class MeasurementRecord(Record):
    """The total power of the site at one point in time."""

    kind = "measurement"

    id: Id = Field(alias="measurement_id")
    event_time: Timestamp = Field(alias="observed_at")
    site_id: Id
    power_kw: float = Field(allow_inf_nan=False)


class Outcome(StrEnum):
    """What was done with a record."""

    USED = "used"
    DUPLICATE = "duplicate"
    CONFLICTING = "conflicting"
    """Another record with the same ID or key has different content."""
    IMPOSSIBLE_TIME = "impossible_time"
    """Its event time is after its ingestion time."""
    UNKNOWN_EVENT = "unknown_event"
    """Its event type is not in the settings."""
    UNKNOWN_COMMAND = "unknown_command"
    """No record of the command was received."""
    OUT_OF_SCOPE = "out_of_scope"
    """It belongs to another site or to an unknown controller."""
    MALFORMED = "malformed"
    """A required field is missing or invalid."""


class RecordOutcome(BaseModel):
    kind: str
    record_id: str
    received_at: Timestamp | None
    outcome: Outcome
    reason: str | None = None

    @classmethod
    def of(cls, record: Record, outcome: Outcome) -> "RecordOutcome":
        return cls(
            kind=record.kind,
            record_id=record.id,
            received_at=record.received_at,
            outcome=outcome,
        )


class RecordSet(BaseModel):
    """All records received for one site. Their order has no meaning."""

    commands: list[CommandRecord] = []
    events: list[EventRecord] = []
    measurements: list[MeasurementRecord] = []
    malformed: list[RecordOutcome] = []

    def received_by(self, time: datetime) -> "RecordSet":
        def until[R: Record | RecordOutcome](records: list[R]) -> list[R]:
            return [r for r in records if (r.received_at or time) <= time]

        return RecordSet(
            commands=until(self.commands),
            events=until(self.events),
            measurements=until(self.measurements),
            malformed=until(self.malformed),
        )
