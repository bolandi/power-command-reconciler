from tests.helpers import (
    CONTROLLER,
    applied,
    event,
    measurement,
    new_command,
    outcomes,
    records,
)


def test_different_content_with_the_same_id_is_not_used(run):
    first = measurement("m", 7900, "14:06:00")
    other = measurement("m", 9900, "14:06:00", received="14:06:05")
    site = run(records([new_command()], applied(), [first, other]))
    assert site.measurements == []
    assert outcomes(site, "m") == ["conflicting", "conflicting"]


def test_record_observed_after_it_was_received_is_not_used(run):
    future = measurement("m", 7900, "14:09:00", received="14:06:00")
    site = run(records(measurements=[future]))
    assert site.measurements == []
    assert outcomes(site, "m") == ["impossible_time"]


def test_clock_skew_within_the_allowance_is_accepted(run):
    ahead = measurement("m", 7900, "14:06:05", received="14:06:00")
    site = run(records(measurements=[ahead]), "14:06:00")
    assert site.current_power.age_seconds == 0


def test_records_of_another_site_or_controller_are_not_used(run):
    raw = records(
        [new_command(site_id="elsewhere")],
        [event("e", "command_applied", "14:05:10", controller_id="elsewhere")],
        [measurement("m", 1, "14:06:00", site_id="elsewhere")],
    )
    site = run(raw)
    assert [e.outcome for e in site.record_outcomes] == ["out_of_scope"] * 3
    assert [c.controller_id for c in site.controllers] == [CONTROLLER]
