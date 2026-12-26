from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel

from .records import CommandRecord, Timestamp


class Severity(StrEnum):
    """The color on the board, most urgent first."""

    CRITICAL = "critical"
    WARNING = "warning"
    OK = "ok"
    INACTIVE = "inactive"

    @property
    def rank(self) -> int:
        """0 is the most urgent."""
        return list(Severity).index(self)


class Discrepancy(StrEnum):
    """A mismatch between a command and the other records.

    It is computed by `check_commands`. No record contains it.
    """

    OVERDUE = "overdue"
    """There is no applied event within `apply_timeout_seconds`."""
    OUT_OF_SYNC = "out_of_sync"
    """The controller applied another command while this one was effective."""
    CONFLICT = "conflict"
    """The command records contradict each other."""


class HistoryEntry(BaseModel):
    """A state or a discrepancy of a command, and when it began."""

    at: Timestamp
    event: str
    record_id: str | None = None
    """The record that reports the state. A discrepancy has none."""


class Uncertainty(BaseModel):
    """Something about a command that the records do not prove."""

    code: str
    message: str
    record_id: str


class Command(BaseModel):
    """A power limit for one controller, and what happened to it."""

    records: list[CommandRecord]
    """The first record, and any later one with different content."""
    contradictory: bool = False
    """Its records are different, or it replaces itself through others."""
    effective_from: Timestamp
    """`effective_at`, or `received_at` if that is later."""
    effective_until: Timestamp
    """Exclusive. It is `expires_at`, or the start of a replacement."""
    state: str
    """The last step that the controller reported."""
    applied_at: Timestamp | None = None
    """The event time of the first applied event."""
    severity: Severity = Severity.INACTIVE
    history: list[HistoryEntry]
    uncertainties: list[Uncertainty] = []

    @property
    def record(self) -> CommandRecord:
        return self.records[0]

    @property
    def key(self) -> str:
        return self.record.idempotency_key

    def is_effective(self, time: datetime) -> bool:
        return self.effective_from <= time < self.effective_until

    def add_uncertainty(self, code: str, message: str, record_id: str) -> None:
        self.uncertainties.append(
            Uncertainty(code=code, message=message, record_id=record_id)
        )
