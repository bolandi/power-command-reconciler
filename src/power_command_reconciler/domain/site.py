from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel

from .command import Command, Severity
from .records import RecordOutcome, Timestamp


class Connection(StrEnum):
    CONNECTED = "connected"
    DISCONNECTED = "disconnected"


class Controller(BaseModel):
    """The device at the site that enforces the limits."""

    controller_id: str
    connection: Connection | None
    """The last one that the controller reported."""
    connection_reported_at: Timestamp | None
    commands: list[Command]
    """In the order in which they start."""

    def effective_command(self, time: datetime) -> Command | None:
        """None if no command is effective, or if there is a conflict."""
        effective = [c for c in self.commands if c.is_effective(time)]
        if len(effective) == 1 and not effective[0].contradictory:
            return effective[0]
        return None


class Measurement(BaseModel):
    """A power measurement, compared with the limit at that time."""

    measurement_id: str
    observed_at: Timestamp
    power_kw: float
    limit_kw: float | None
    over_limit: bool


class CurrentPower(BaseModel):
    measurement: Measurement
    """The latest one."""
    age_seconds: float
    stale: bool
    """It is too old, or the limit has changed since."""


class SiteState(BaseModel):
    """The state of a site at the time `as_of`."""

    site_id: str
    name: str
    as_of: Timestamp
    severity: Severity
    limit_kw: float | None
    """The lowest effective limit."""
    current_power: CurrentPower | None
    controllers: list[Controller]
    measurements: list[Measurement]
    record_outcomes: list[RecordOutcome]
