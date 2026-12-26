from datetime import datetime

from ..config import SiteSettings
from ..domain.command import Severity
from ..domain.records import (
    EventRecord,
    Outcome,
    RecordOutcome,
    RecordSet,
    add_seconds,
)
from ..domain.site import Connection, Controller, CurrentPower, SiteState
from .check_commands import check_commands
from .check_power import compare_with_limit, find_current_power, limit_at
from .track_commands import apply_events, create_commands
from .validate_records import validate_records


def reconcile(
    records: RecordSet, settings: SiteSettings, as_of: datetime
) -> SiteState:
    """Calculate the state of a site at the time `as_of`.

    This is a pure function: the state depends only on the arguments, and the
    arguments are not changed. Records received after `as_of` are not used.
    """
    received = records.received_by(as_of)
    outcomes = list(received.malformed)
    valid = validate_records(received, settings, outcomes)

    with_commands = {r.controller_id for r in valid.commands}
    others = sorted(with_commands - settings.controllers.keys())
    controllers = [
        _reconcile_controller(controller_id, valid, settings, as_of, outcomes)
        for controller_id in [*settings.controllers, *others]
    ]

    measurements = compare_with_limit(valid.measurements, controllers, settings)
    outcomes += [RecordOutcome.of(r, Outcome.USED) for r in valid.measurements]
    limit = limit_at(controllers, as_of)
    power = find_current_power(measurements, limit, settings, as_of)
    return SiteState(
        site_id=settings.site_id,
        name=settings.name or settings.site_id,
        as_of=as_of,
        severity=_site_severity(controllers, limit, power, as_of),
        limit_kw=limit,
        current_power=power,
        controllers=controllers,
        measurements=measurements,
        record_outcomes=sorted(outcomes, key=_outcome_order),
    )


def _outcome_order(o: RecordOutcome) -> tuple[str, ...]:
    return o.kind, o.record_id, str(o.received_at), o.outcome, str(o.reason)


def _reconcile_controller(
    controller_id: str,
    valid: RecordSet,
    site_settings: SiteSettings,
    as_of: datetime,
    outcomes: list[RecordOutcome],
) -> Controller:
    settings = site_settings.controller(controller_id)
    states = [None, *Connection, *settings.transitions.root]

    def order(e: EventRecord) -> tuple[datetime, int, str]:
        """With the same event time, events follow the order of the states."""
        return e.event_time, states.index(settings.meaning_of(e)), e.id

    records = [r for r in valid.commands if r.controller_id == controller_id]
    events = [e for e in valid.events if e.controller_id == controller_id]
    events.sort(key=order)
    connections = [e for e in events if settings.meaning_of(e) in [*Connection]]
    applied = [
        e for e in events if settings.meaning_of(e) == settings.applied_state
    ]

    commands = create_commands(records, settings.transitions.first, outcomes)
    apply_events(commands, events, settings, outcomes)
    check_commands(commands, connections, applied, settings, as_of)

    last = connections[-1] if connections else None
    return Controller(
        controller_id=controller_id,
        connection=settings.event_names[last.event_type] if last else None,
        connection_reported_at=last.event_time if last else None,
        commands=commands,
    )


def _site_severity(
    controllers: list[Controller],
    limit: float | None,
    power: CurrentPower | None,
    as_of: datetime,
) -> Severity:
    severities = [
        command.severity
        for controller in controllers
        for command in controller.commands
        if command.is_effective(as_of)
    ]
    if limit is not None:
        if power is None or power.stale:
            severities.append(Severity.WARNING)
        elif power.measurement.over_limit:
            severities.append(Severity.CRITICAL)
    return min(severities, key=lambda s: s.rank, default=Severity.INACTIVE)


def timeline(
    records: RecordSet, settings: SiteSettings, end: datetime
) -> list[SiteState]:
    """The state at each point in time at which it can change, until `end`."""
    received = records.received_by(end)
    all_records = [*received.commands, *received.events, *received.measurements]
    times = {end, *(r.received_at for r in all_records)}
    first = min(times)
    for r in received.commands:
        start = max(r.effective_at, r.received_at)
        timeout = settings.controller(r.controller_id).apply_timeout_seconds
        times |= {start, add_seconds(start, timeout), r.expires_at}
    max_age = settings.telemetry_stale_after_seconds
    times |= {add_seconds(r.event_time, max_age) for r in received.measurements}
    return [
        reconcile(records, settings, time)
        for time in sorted(times)
        if first <= time <= end
    ]
