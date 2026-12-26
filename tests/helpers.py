from datetime import UTC, datetime

SITE, CONTROLLER, OTHER_CONTROLLER = "site-1", "controller-1", "controller-2"

# ---------- input ----------


def stamp(clock: str) -> str:
    return f"2026-08-12T{clock}Z"


def at(clock: str) -> datetime:
    return datetime.fromisoformat(stamp(clock)).astimezone(UTC)


def records(commands=(), events=(), measurements=()) -> dict:
    return {
        "command_requests": list(commands),
        "controller_events": list(events),
        "telemetry_measurements": list(measurements),
    }


def new_command(
    key="A",
    limit=8000,
    start="14:05:00",
    end="14:30:00",
    received="14:00:00",
    **extra,
) -> dict:
    return {
        "request_id": f"req-{key}",
        "received_at": stamp(received),
        "idempotency_key": key,
        "site_id": SITE,
        "controller_id": CONTROLLER,
        "target_max_power_kw": limit,
        "effective_at": stamp(start),
        "expires_at": stamp(end),
    } | extra


def event(
    event_id, event_type, occurred, ref="A", received=None, **extra
) -> dict:
    return {
        "event_id": event_id,
        "event_type": event_type,
        "controller_id": CONTROLLER,
        "command_ref": ref,
        "occurred_at": stamp(occurred),
        "received_at": stamp(received or occurred),
    } | extra


def measurement(
    measurement_id, power, observed, received=None, **extra
) -> dict:
    return {
        "measurement_id": measurement_id,
        "site_id": SITE,
        "observed_at": stamp(observed),
        "received_at": stamp(received or observed),
        "power_kw": power,
    } | extra


def applied(ref="A", occurred="14:05:20", **extra) -> list[dict]:
    """A complete, tidy sequence that ends in `applied`."""
    return [
        event(
            f"{ref}-retrieved", "command_retrieved", "14:05:01", ref, **extra
        ),
        event(f"{ref}-accepted", "command_accepted", "14:05:02", ref, **extra),
        event(f"{ref}-applied", "command_applied", occurred, ref, **extra),
    ]


# ---------- output ----------


def command(site, key="A"):
    commands = (c for x in site.controllers for c in x.commands)
    return next(c for c in commands if c.key == key)


def history(site, key="A") -> list[str]:
    return [f"{e.at:%H:%M:%S} {e.event}" for e in command(site, key).history]


def discrepancies(site, key="A") -> set[str]:
    return {e.event for e in command(site, key).history if not e.record_id}


def uncertainties(site, key="A") -> set[str]:
    return {u.code for u in command(site, key).uncertainties}


def outcomes(site, record_id) -> list[str]:
    return [e.outcome for e in site.record_outcomes if e.record_id == record_id]
