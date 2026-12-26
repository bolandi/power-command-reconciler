import json
from pathlib import Path

import pytest

from power_command_reconciler import Config, parse_records, reconcile
from tests.helpers import (
    SITE,
    applied,
    at,
    event,
    measurement,
    new_command,
    records,
)


@pytest.fixture
def config_data() -> dict:
    """The settings in `tests/sites.json`."""
    return json.loads(Path(__file__).with_name("sites.json").read_text())


@pytest.fixture
def run(config_data):
    """Calculate the state at a time of day. Keywords replace settings."""

    def _run(raw, clock="14:18:30", **settings):
        config_data["sites"][1]["controllers"][0].update(settings)
        site_settings = Config(config_data).site(SITE)
        return reconcile(parse_records(raw), site_settings, at(clock))

    return _run


@pytest.fixture
def messy() -> dict:
    """Two commands, with late and duplicated records and equal times."""
    return records(
        [
            new_command("A"),
            new_command("A", received="14:00:02", request_id="req-A-again"),
            new_command(
                "B",
                7500,
                start="14:15:00",
                received="14:12:00",
                replaces_idempotency_key="A",
            ),
        ],
        [
            event("off", "controller_disconnected", "14:04:45", None),
            event("on", "controller_connected", "14:06:00", None),
            *applied("A", "14:06:40"),
            event(
                "A-again", "command_applied", "14:06:45", received="14:16:00"
            ),
            event("B-retrieved", "command_retrieved", "14:15:10", "B"),
            event("B-applied", "command_applied", "14:15:20", "B"),
            event("B-accepted", "command_accepted", "14:15:20", "B"),
        ],
        [
            measurement("late", 9100, "14:05:30", received="14:08:00"),
            measurement("in-time", 7900, "14:07:00"),
            measurement("tie-1", 7400, "14:17:00"),
            measurement("tie-2", 7450, "14:17:00"),
        ],
    )
