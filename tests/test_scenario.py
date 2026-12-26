import json

import pytest

from power_command_reconciler.domain.records import RecordSet
from power_command_reconciler.scenario import Scenario, ScenarioError
from tests.helpers import (
    applied,
    at,
    measurement,
    new_command,
    outcomes,
    records,
    stamp,
)


@pytest.fixture
def load(tmp_path):
    def _load(raw):
        path = tmp_path / "scenario.json"
        path.write_text(json.dumps(raw))
        return Scenario.load(path)

    return _load


def test_file_needs_only_as_of_and_a_site(load):
    scenario = load({"as_of": stamp("14:00:00"), "site": {"site_id": "any"}})
    assert scenario.as_of == at("14:00:00")
    assert scenario.records == RecordSet()


def test_new_fields_and_sections_change_nothing(run, messy):
    before = run(messy)
    for section in messy.values():
        for record in section:
            record |= {"new_field": 1, "another": {"nested": [1, 2]}}
    messy["new_section"] = [{"anything": True}]
    assert run(messy) == before


@pytest.mark.parametrize(
    "broken",
    [
        pytest.param("not an object", id="not an object"),
        pytest.param({"measurement_id": "bad"}, id="missing fields"),
        pytest.param(
            measurement("bad", "a lot", "14:06:00"), id="not a number"
        ),
        pytest.param(
            measurement("bad", 1, "14:06:00")
            | {"observed_at": "2026-08-12T14:06:00"},
            id="no time zone",
        ),
        pytest.param(
            measurement("bad", 1, "14:06:00")
            | {"observed_at": "0001-01-01T00:00:00+05:00"},
            id="time out of range",
        ),
    ],
)
def test_malformed_record_does_not_stop_the_others(run, broken):
    measurements = [broken, measurement("m", 7900, "14:06:00")]
    site = run(records([new_command()], applied(), measurements), "14:06:10")
    assert site.severity == "ok"
    assert [e.outcome for e in site.record_outcomes].count("malformed") == 1


def test_command_without_a_maximum_power_is_not_used(run):
    incomplete = new_command()
    del incomplete["target_max_power_kw"]
    assert outcomes(run(records([incomplete])), "req-A") == ["malformed"]


@pytest.mark.parametrize(
    "raw",
    [
        pytest.param([], id="not an object"),
        pytest.param({"as_of": stamp("14:00:00")}, id="no site"),
        pytest.param({"site": {"site_id": "any"}}, id="no as_of"),
        pytest.param({"command_requests": {}}, id="section is not a list"),
    ],
)
def test_file_that_cannot_be_used_is_an_error(load, raw):
    with pytest.raises(ScenarioError):
        load(raw)
