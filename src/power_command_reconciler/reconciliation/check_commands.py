from datetime import datetime

from ..config import ControllerSettings
from ..domain.command import Command, Discrepancy, HistoryEntry, Severity
from ..domain.records import EventRecord, add_seconds
from ..domain.site import Connection


def check_commands(
    commands: list[Command],
    connections: list[EventRecord],
    applied: list[EventRecord],
    settings: ControllerSettings,
    as_of: datetime,
) -> None:
    """Add the discrepancies, uncertainties and severity of each command.

    `connections` are the connection events of the controller, and `applied`
    its applied events. Both are sorted by event time.
    """
    for command in commands:
        discrepancies = {
            Discrepancy.OVERDUE: _overdue_at(command, settings),
            Discrepancy.CONFLICT: _conflict_at(command, commands),
            Discrepancy.OUT_OF_SYNC: _out_of_sync_at(command, applied),
        }
        found = [
            HistoryEntry(at=time, event=discrepancy)
            for discrepancy, time in discrepancies.items()
            if time and time <= as_of and command.is_effective(time)
        ]
        command.history += found
        command.history.sort(key=lambda entry: entry.at)
        command.severity = _severity(command, bool(found), as_of)
        _add_uncertainties(command, connections, applied, settings, as_of)


def _overdue_at(
    command: Command, settings: ControllerSettings
) -> datetime | None:
    timeout = settings.apply_timeout_seconds
    latest = add_seconds(command.effective_from, timeout)
    in_time = command.applied_at and command.applied_at <= latest
    return None if in_time else latest


def _conflict_at(command: Command, commands: list[Command]) -> datetime | None:
    if command.contradictory:
        return command.effective_from
    overlaps = (
        max(command.effective_from, other.effective_from)
        for other in commands
        if other is not command
        and max(command.effective_from, other.effective_from)
        < min(command.effective_until, other.effective_until)
    )
    return min(overlaps, default=None)


def _out_of_sync_at(
    command: Command, applied: list[EventRecord]
) -> datetime | None:
    if command.applied_at is None:
        return None
    changes = (
        event.event_time
        for event in applied
        if event.command_ref != command.key
        and event.event_time > command.applied_at
        and command.is_effective(event.event_time)
    )
    return min(changes, default=None)


def _severity(
    command: Command, has_discrepancies: bool, as_of: datetime
) -> Severity:
    start, end = command.effective_from, command.effective_until
    if has_discrepancies:
        return Severity.CRITICAL
    if start >= end or as_of < start:
        return Severity.INACTIVE
    if command.applied_at and command.applied_at < end:
        return Severity.OK
    return Severity.WARNING


def _add_uncertainties(
    command: Command,
    connections: list[EventRecord],
    applied: list[EventRecord],
    settings: ControllerSettings,
    as_of: datetime,
) -> None:
    start, effective_at = command.effective_from, command.record.effective_at

    early = [
        e
        for e in command.history
        if e.at < effective_at
        and e.record_id
        and e.event != settings.transitions.first
    ]
    if early:
        seconds = (effective_at - early[0].at).total_seconds()
        command.add_uncertainty(
            "delivered_early",
            f"The controller received it {seconds:g} s before its start and "
            "may have applied it too early.",
            str(early[0].record_id),
        )

    before = [e for e in connections if e.event_time <= start <= as_of]
    if before and settings.meaning_of(before[-1]) == Connection.DISCONNECTED:
        command.add_uncertainty(
            "offline_at_start",
            "The controller was offline when the command started.",
            before[-1].id,
        )

    ended = command.effective_until <= as_of
    if ended and applied and applied[-1].command_ref == command.key:
        command.add_uncertainty(
            "may_still_be_applied",
            "It has ended, but the controller has not applied another command.",
            applied[-1].id,
        )
