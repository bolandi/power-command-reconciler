from collections import defaultdict
from collections.abc import Callable

from ..config import SiteSettings
from ..domain.records import (
    EventRecord,
    MeasurementRecord,
    Outcome,
    Record,
    RecordOutcome,
    RecordSet,
)


def validate_records(
    records: RecordSet, settings: SiteSettings, outcomes: list[RecordOutcome]
) -> RecordSet:
    """Remove duplicates and invalid records. Add an outcome for each one."""

    def keep[R: Record](
        candidates: list[R], is_valid: Callable[[R], bool], otherwise: Outcome
    ) -> list[R]:
        valid = []
        for r in candidates:
            if is_valid(r):
                valid.append(r)
            else:
                outcomes.append(RecordOutcome.of(r, otherwise))
        return valid

    def has_possible_time(r: EventRecord | MeasurementRecord) -> bool:
        seconds_ahead = (r.event_time - r.received_at).total_seconds()
        return seconds_ahead <= settings.clock_skew_allowance_seconds

    scope, time = Outcome.OUT_OF_SCOPE, Outcome.IMPOSSIBLE_TIME
    site_id = settings.site_id
    commands = keep(records.commands, lambda r: r.site_id == site_id, scope)
    # An event has no site ID. Its controller shows where it belongs.
    controllers = {*settings.controllers, *(r.controller_id for r in commands)}
    events = _deduplicate(records.events, outcomes)
    events = keep(events, lambda r: r.controller_id in controllers, scope)
    measurements = _deduplicate(records.measurements, outcomes)
    measurements = keep(measurements, lambda r: r.site_id == site_id, scope)
    return RecordSet(
        commands=commands,
        events=keep(events, has_possible_time, time),
        measurements=keep(measurements, has_possible_time, time),
    )


def _deduplicate[R: Record](
    records: list[R], outcomes: list[RecordOutcome]
) -> list[R]:
    """One record for each ID, or none if the content is not the same."""
    by_id: dict[str, list[R]] = defaultdict(list)
    for r in sorted(records, key=lambda r: r.received_at):
        by_id[r.id].append(r)

    unique = []
    for first, *others in by_id.values():
        same_time = {"received_at": first.received_at}
        if all(r.model_copy(update=same_time) == first for r in others):
            unique.append(first)
            outcomes += [RecordOutcome.of(r, Outcome.DUPLICATE) for r in others]
        else:
            outcomes += [
                RecordOutcome.of(r, Outcome.CONFLICTING)
                for r in [first, *others]
            ]
    return unique
