from datetime import datetime

from ..config import SiteSettings
from ..domain.records import MeasurementRecord
from ..domain.site import Controller, CurrentPower, Measurement


def limit_at(controllers: list[Controller], time: datetime) -> float | None:
    """The lowest effective limit. Each limit applies to the whole site."""
    effective = (c.effective_command(time) for c in controllers)
    return min(
        (c.record.target_max_power_kw for c in effective if c), default=None
    )


def compare_with_limit(
    records: list[MeasurementRecord],
    controllers: list[Controller],
    settings: SiteSettings,
) -> list[Measurement]:
    """Compare each measurement with the limit at its event time."""

    def order(r: MeasurementRecord) -> tuple[datetime, float, str]:
        """With the same event time, the highest power is the latest."""
        return r.event_time, r.power_kw, r.id

    tolerance = settings.power_tolerance_percent / 100
    measurements = []
    for r in sorted(records, key=order):
        limit = limit_at(controllers, r.event_time)
        over_limit = (
            limit is not None and r.power_kw - limit > limit * tolerance
        )
        measurements.append(
            Measurement(
                measurement_id=r.id,
                observed_at=r.event_time,
                power_kw=r.power_kw,
                limit_kw=limit,
                over_limit=over_limit,
            )
        )
    return measurements


def find_current_power(
    measurements: list[Measurement],
    limit: float | None,
    settings: SiteSettings,
    as_of: datetime,
) -> CurrentPower | None:
    if not measurements:
        return None
    latest = measurements[-1]
    age = max(0.0, (as_of - latest.observed_at).total_seconds())
    too_old = age >= settings.telemetry_stale_after_seconds
    limit_changed = limit is not None and limit != latest.limit_kw
    return CurrentPower(
        measurement=latest, age_seconds=age, stale=too_old or limit_changed
    )
