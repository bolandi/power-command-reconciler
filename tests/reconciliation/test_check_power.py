import pytest

from tests.helpers import applied, command, measurement, new_command, records


def measured(power, observed="14:06:00", **times) -> dict:
    """One measurement, and an applied command with a limit of 8,000 kW."""
    m = measurement("m", power, observed, **times)
    return records([new_command()], applied(), [m])


@pytest.mark.parametrize(
    ("power", "over_limit"), [(8000, False), (8080, False), (8080.5, True)]
)
def test_power_is_over_the_limit_only_beyond_the_tolerance(
    run, power, over_limit
):
    site = run(measured(power), "14:06:10")
    assert site.measurements[0].over_limit is over_limit


def test_power_over_the_limit_is_critical_for_the_site_only(run):
    site = run(measured(9900), "14:06:10")
    assert site.severity == "critical"
    assert command(site).severity == "ok"


@pytest.mark.parametrize(
    ("observed", "limit"),
    [
        pytest.param("14:04:59", None, id="before the command"),
        pytest.param("14:05:00", 8000, id="at its start"),
        pytest.param("14:30:00", None, id="at its end"),
    ],
)
def test_measurement_is_compared_with_the_limit_at_observed_at(
    run, observed, limit
):
    site = run(measured(9900, observed, received="14:31:00"), "14:32:00")
    assert site.measurements[0].limit_kw == limit
    assert site.measurements[0].over_limit is (limit is not None)


def test_age_of_a_measurement_counts_from_observed_at(run):
    site = run(measured(7900, "14:05:30", received="14:06:00"), "14:06:10")
    assert site.current_power.age_seconds == 40


@pytest.mark.parametrize(
    ("clock", "stale"), [("14:07:59", False), ("14:08:00", True)]
)
def test_measurement_is_stale_when_it_is_too_old(run, clock, stale):
    assert run(measured(7900), clock).current_power.stale is stale


@pytest.mark.parametrize(
    ("observed", "stale", "severity"),
    [("14:04:59", True, "warning"), ("14:05:00", False, "critical")],
)
def test_measurement_is_stale_when_the_limit_has_changed_since(
    run, observed, stale, severity
):
    site = run(measured(9900, observed), "14:05:21")
    assert site.current_power.stale is stale
    assert site.severity == severity


def test_missing_measurement_is_a_warning_while_a_limit_is_effective(run):
    site = run(records([new_command()], applied()), "14:06:00")
    assert site.current_power is None
    assert command(site).severity == "ok"
    assert site.severity == "warning"
