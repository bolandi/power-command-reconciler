from ..config import ControllerSettings
from ..domain.command import Command, HistoryEntry
from ..domain.records import (
    CommandRecord,
    EventRecord,
    Outcome,
    RecordOutcome,
)
from ..domain.site import Connection


def create_commands(
    records: list[CommandRecord],
    first_state: str,
    outcomes: list[RecordOutcome],
) -> list[Command]:
    """Create one command for each idempotency key, sorted by start."""

    def order(r: CommandRecord) -> tuple[object, ...]:
        """With the same ingestion time, the lowest limit is first."""
        return r.received_at, r.content, r.id, r.reason or ""

    commands: dict[str, Command] = {}
    for r in sorted(records, key=order):
        command = commands.get(r.idempotency_key)
        outcome = Outcome.USED
        if command is None:
            commands[r.idempotency_key] = _create_command(r, first_state)
        elif r.content in [known.content for known in command.records]:
            outcome = Outcome.DUPLICATE
        else:
            outcome = Outcome.CONFLICTING
            command.records.append(r)
            command.contradictory = True
        outcomes.append(RecordOutcome.of(r, outcome))

    _apply_replacements(commands)
    return sorted(commands.values(), key=lambda c: (c.effective_from, c.key))


def _create_command(r: CommandRecord, first_state: str) -> Command:
    first = HistoryEntry(at=r.received_at, event=first_state, record_id=r.id)
    return Command(
        records=[r],
        effective_from=max(r.effective_at, r.received_at),
        effective_until=r.expires_at,
        state=first_state,
        history=[first],
    )


def _apply_replacements(commands: dict[str, Command]) -> None:
    """End each command when the first command that replaces it starts."""
    replaced = {key: _replaced_keys(c, commands) for key, c in commands.items()}
    for key, command in commands.items():
        if key in replaced[key]:
            command.contradictory = True
            continue
        starts = [
            new.effective_from
            for new in commands.values()
            if key in replaced[new.key]
        ]
        command.effective_until = min([command.effective_until, *starts])

        target = command.record.replaces_idempotency_key
        if target is not None and target not in commands:
            command.add_uncertainty(
                "replaces_unknown_command",
                f"It replaces {target}, but no record of that command was "
                "received.",
                command.record.id,
            )


def _replaced_keys(command: Command, commands: dict[str, Command]) -> set[str]:
    """The commands that it replaces, and those that they replace."""
    keys: set[str] = set()
    key = command.record.replaces_idempotency_key
    while key in commands and key not in keys:
        keys.add(key)
        key = commands[key].record.replaces_idempotency_key
    return keys


def apply_events(
    commands: list[Command],
    events: list[EventRecord],
    settings: ControllerSettings,
    outcomes: list[RecordOutcome],
) -> None:
    """Update the state of each command. `events` are sorted by event time."""
    by_key = {command.key: command for command in commands}
    for event in events:
        meaning = settings.meaning_of(event)
        command = by_key.get(event.command_ref or "")
        outcome = Outcome.USED
        if meaning is None:
            outcome = Outcome.UNKNOWN_EVENT
        elif meaning not in list(Connection):
            if command is None:
                outcome = Outcome.UNKNOWN_COMMAND
            else:
                _change_state(command, event, meaning, settings)
        outcomes.append(RecordOutcome.of(event, outcome))


def _change_state(
    command: Command,
    event: EventRecord,
    reported: str,
    settings: ControllerSettings,
) -> None:
    before, time = command.state, event.event_time
    if not settings.transitions.is_next(before, reported):
        command.add_uncertainty(
            "unexpected_step",
            f"It was reported as {reported} when it was {before}.",
            event.id,
        )
    if settings.transitions.is_later(before, reported):
        command.state = reported
        command.history.append(
            HistoryEntry(at=time, event=reported, record_id=event.id)
        )
    if reported == settings.applied_state:
        if command.applied_at is None:
            command.applied_at = time
        else:
            command.add_uncertainty(
                "applied_again",
                f"It was reported as applied at {command.applied_at:%H:%M:%S} "
                f"and at {time:%H:%M:%S}. The controller either sent the "
                "report again or applied the command again.",
                event.id,
            )
