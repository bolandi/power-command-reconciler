import json

import pytest

from power_command_reconciler import Config, parse_records, reconcile
from power_command_reconciler.config import ConfigError, Transitions
from tests.helpers import (
    CONTROLLER,
    OTHER_CONTROLLER,
    SITE,
    applied,
    at,
    command,
    event,
    new_command,
    records,
)


def test_setting_that_is_not_written_comes_from_the_default(config_data):
    site = Config(config_data).site(SITE)
    assert site.controller(CONTROLLER).apply_timeout_seconds == 90
    assert site.controller("another").apply_timeout_seconds == 60
    assert site.telemetry_stale_after_seconds == 120


def test_site_that_is_not_in_the_file_gets_the_defaults(config_data):
    site = Config(config_data).site("new")
    assert (site.site_id, site.controllers) == ("new", {})
    assert site.controller("c").controller_id == "c"


@pytest.mark.parametrize(
    ("setting", "value"),
    [
        pytest.param("telemetry_stale_after_secs", 5, id="misspelled"),
        pytest.param("telemetry_stale_after_seconds", "120", id="wrong type"),
        pytest.param("power_tolerance_percent", -1, id="impossible value"),
        pytest.param("controllers", [], id="no default controller"),
    ],
)
def test_wrong_setting_is_an_error(config_data, setting, value):
    config_data["sites"][0][setting] = value
    with pytest.raises(ConfigError, match=rf"{setting}|missing: 'default'"):
        Config(config_data)


@pytest.mark.parametrize(
    ("setting", "value", "message"),
    [
        ("transitions", {}, "at least one state"),
        ("transitions", {"new": ["done"]}, "'done' is not in the list"),
        ("transitions", {"new": ["done"], "done": ["new"]}, "leads back"),
        ("event_names", {"command_done": "done"}, "not in transitions"),
        ("applied_state", "requested", "after the first"),
    ],
)
def test_states_that_do_not_fit_together_are_an_error(
    config_data, setting, value, message
):
    config_data["sites"][0]["controllers"][0][setting] = value
    with pytest.raises(ConfigError, match=message):
        Config(config_data)


def test_missing_setting_is_an_error(config_data):
    del config_data["sites"][0]["power_tolerance_percent"]
    with pytest.raises(ConfigError, match="power_tolerance_percent"):
        Config(config_data)


def test_site_listed_more_than_once_is_an_error(config_data):
    config_data["sites"].append(config_data["sites"][1])
    with pytest.raises(ConfigError, match="same site_id"):
        Config(config_data)


# ---------- transitions ----------


TRANSITIONS = Transitions(
    {
        "new": ["accepted"],
        "accepted": ["applied", "rejected"],
        "applied": ["applied"],
        "rejected": [],
    }
)


@pytest.mark.parametrize(
    ("state", "other", "is_next", "is_later"),
    [
        ("new", "accepted", True, True),
        ("new", "applied", False, True),
        ("accepted", "new", False, False),
        ("applied", "applied", True, False),
        ("applied", "rejected", False, False),
    ],
)
def test_which_state_can_follow_which(state, other, is_next, is_later):
    assert TRANSITIONS.is_next(state, other) is is_next
    assert TRANSITIONS.is_later(state, other) is is_later


def test_new_state_needs_only_settings(run, config_data):
    controller = config_data["sites"][0]["controllers"][0]
    controller["event_names"]["command_rejected"] = "rejected"
    controller["transitions"]["retrieved"].append("rejected")
    controller["transitions"]["rejected"] = []
    events = [
        event("e1", "command_retrieved", "14:05:01"),
        event("e2", "command_rejected", "14:05:02"),
    ]
    assert command(run(records([new_command()], events))).state == "rejected"


def test_each_controller_can_have_its_own_states(run, config_data):
    config_data["sites"][1]["controllers"].append(
        {
            "controller_id": OTHER_CONTROLLER,
            "event_names": {"ACK": "enforced"},
            "transitions": {"sent": ["enforced"], "enforced": []},
            "applied_state": "enforced",
        }
    )
    other = {"controller_id": OTHER_CONTROLLER}
    commands = [new_command("A"), new_command("B", **other)]
    acknowledged = event("e", "ACK", "14:05:10", "B", **other)
    site = run(records(commands, [*applied("A"), acknowledged]))
    assert command(site, "A").state == "applied"
    assert command(site, "B").state == "enforced"
    assert command(site, "B").severity == "ok"


def test_names_of_the_states_have_no_meaning_in_the_code(messy, config_data):
    def result(config) -> str:
        settings = Config(config).site(SITE)
        site = reconcile(parse_records(messy), settings, at("14:18:30"))
        return site.model_dump_json()

    renamed = json.dumps(config_data)
    for state in ("requested", "retrieved", "accepted", "applied"):
        renamed = renamed.replace(f'"{state}"', f'"my_{state}"')
    after = result(json.loads(renamed))
    assert '"state":"my_applied"' in after
    assert after.replace("my_", "") == result(config_data)
