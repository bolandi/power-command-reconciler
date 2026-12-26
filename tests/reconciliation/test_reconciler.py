import random
from collections import Counter

import pytest

from power_command_reconciler import Config, parse_records, reconcile, timeline
from tests.helpers import (
    CONTROLLER,
    OTHER_CONTROLLER,
    SITE,
    applied,
    at,
    command,
    discrepancies,
    history,
    measurement,
    new_command,
    records,
    stamp,
)

ID_FIELDS = {
    "command_requests": "request_id",
    "controller_events": "event_id",
    "telemetry_measurements": "measurement_id",
}


class TestGuarantees:
    """They are tested with the records of the `messy` fixture."""

    def test_reconcile_is_a_pure_function(self, messy, config_data):
        """The arguments decide the state, and they are not changed."""
        settings = Config(config_data).site(SITE)
        record_set = parse_records(messy)
        first = reconcile(record_set, settings, at("14:18:30"))
        reconcile(record_set, settings, at("14:07:00"))
        assert reconcile(record_set, settings, at("14:18:30")) == first
        assert record_set == parse_records(messy)
        assert settings == Config(config_data).site(SITE)

    @pytest.mark.parametrize("seed", range(5))
    def test_order_of_the_records_does_not_matter(self, run, messy, seed):
        before = run(messy)
        for section in ID_FIELDS:
            random.Random(seed).shuffle(messy[section])
        assert run(messy) == before

    def test_duplicates_change_only_the_record_outcomes(self, run, messy):
        before = run(messy)
        for section in ID_FIELDS:
            messy[section] *= 3
        after = run(messy)
        assert len(after.record_outcomes) == 3 * len(before.record_outcomes)
        before.record_outcomes = after.record_outcomes
        assert after == before

    def test_past_state_does_not_use_records_received_later(self, run, messy):
        """A consumer that adds the records one by one gets the same state."""
        before = run(messy, "14:07:00")
        for section in ID_FIELDS:
            messy[section] = [
                r
                for r in messy[section]
                if r["received_at"] <= stamp("14:07:00")
            ]
        assert run(messy, "14:07:00") == before

    def test_every_record_has_an_outcome(self, run, messy):
        events = messy["controller_events"]
        unknown = events[0] | {"event_id": "odd", "event_type": "rebooted"}
        events += [{"event_id": "malformed"}, unknown, events[1]]
        given = Counter(r[ID_FIELDS[s]] for s in ID_FIELDS for r in messy[s])
        outcomes = run(messy).record_outcomes
        assert Counter(outcome.record_id for outcome in outcomes) == given


class TestCompleteScenario:
    """The expected values were derived from the records in `messy`."""

    def test_history_of_each_command(self, run, messy):
        site = run(messy)
        assert history(site, "A") == [
            "14:00:00 requested",
            "14:05:01 retrieved",
            "14:05:02 accepted",
            "14:06:30 overdue",
            "14:06:40 applied",
        ]
        assert history(site, "B") == [
            "14:12:00 requested",
            "14:15:10 retrieved",
            "14:15:20 accepted",
            "14:15:20 applied",
        ]

    def test_current_power_is_the_latest_by_event_time(self, run, messy):
        site = run(messy, "14:08:00")
        ids = [m.measurement_id for m in site.measurements]
        assert ids == ["late", "in-time"]
        assert site.current_power.measurement.measurement_id == "in-time"

    def test_highest_power_counts_with_the_same_event_time(self, run, messy):
        assert run(messy).current_power.measurement.power_kw == 7450

    @pytest.mark.parametrize(
        ("clock", "severity"),
        [
            pytest.param("14:04:00", "inactive", id="no effective command"),
            pytest.param("14:05:30", "warning", id="not applied yet"),
            pytest.param("14:06:35", "critical", id="overdue"),
            pytest.param("14:07:10", "critical", id="applied too late"),
            pytest.param("14:15:15", "warning", id="next one not applied yet"),
            pytest.param("14:17:00", "ok", id="applied, power within limit"),
            pytest.param("14:19:00", "warning", id="measurement too old"),
        ],
    )
    def test_severity_of_the_site_over_time(self, run, messy, clock, severity):
        assert run(messy, clock).severity == severity


class TestSeveralControllers:
    @pytest.fixture
    def two_limits(self) -> dict:
        """8,000 kW and 7,500 kW at once, for different controllers."""
        other = {"controller_id": OTHER_CONTROLLER}
        return records(
            [new_command("A", 8000), new_command("B", 7500, **other)],
            [*applied("A"), *applied("B", **other)],
            [measurement("m", 7900, "14:06:00")],
        )

    def test_lowest_limit_applies_to_the_site(self, run, two_limits):
        site = run(two_limits, "14:06:10")
        assert site.limit_kw == 7500
        assert site.severity == "critical", "7,900 kW is over 7,500 kW"
        assert discrepancies(site, "A") == discrepancies(site, "B") == set()

    def test_site_has_the_most_urgent_severity_of_its_commands(
        self, run, two_limits
    ):
        two_limits["controller_events"] = applied("A")
        site = run(two_limits, "14:06:40")
        assert command(site, "A").severity == "ok"
        assert command(site, "B").severity == "critical"
        assert site.severity == "critical"

    def test_controller_that_is_not_in_the_settings_is_included(
        self, run, two_limits
    ):
        ids = [c.controller_id for c in run(two_limits).controllers]
        assert ids == [CONTROLLER, OTHER_CONTROLLER]


class TestTimeline:
    def test_it_has_each_time_at_which_the_state_changes(self, config_data):
        m = measurement("m", 7900, "14:06:00")
        record_set = parse_records(records([new_command()], applied(), [m]))
        settings = Config(config_data).site(SITE)
        states = timeline(record_set, settings, at("14:10:00"))
        severities = {f"{s.as_of:%H:%M:%S}": s.severity for s in states}
        assert list(severities) == [
            "14:00:00",  # the command is received
            "14:05:00",  # it starts
            "14:05:01",  # retrieved
            "14:05:02",  # accepted
            "14:05:20",  # applied
            "14:06:00",  # the measurement is received
            "14:06:30",  # the timeout
            "14:08:00",  # the measurement is too old
            "14:10:00",  # the end
        ]
        assert severities["14:05:00"] == "warning"
        assert severities["14:06:00"] == "ok"
        assert severities["14:08:00"] == "warning"

    def test_last_possible_date_is_accepted(self, config_data):
        """It is a common value for "never"."""
        never = "9999-12-31T23:59:59Z"
        endless = new_command() | {"expires_at": never}
        wrong = measurement("m", 1, "14:06:00") | {"observed_at": never}
        record_set = parse_records(records([endless], measurements=[wrong]))
        settings = Config(config_data).site(SITE)
        *_, last = timeline(record_set, settings, at("14:10:00"))
        assert last.limit_kw == 8000
