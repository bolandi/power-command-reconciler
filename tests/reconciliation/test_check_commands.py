import pytest

from tests.helpers import (
    applied,
    command,
    discrepancies,
    event,
    history,
    measurement,
    new_command,
    outcomes,
    records,
    uncertainties,
)


def severities(run, raw, *clocks) -> list[str]:
    return [command(run(raw, clock)).severity for clock in clocks]


class TestSeverity:
    def test_command_is_a_warning_from_its_start_until_applied(self, run):
        raw = records([new_command()], applied(occurred="14:05:20"))
        clocks = ("14:04:59", "14:05:00", "14:05:19", "14:05:20")
        expected = ["inactive", "warning", "warning", "ok"]
        assert severities(run, raw, *clocks) == expected

    @pytest.mark.parametrize(
        "events",
        [
            pytest.param([], id="never applied"),
            pytest.param(applied(occurred="14:07:00"), id="applied too late"),
        ],
    )
    def test_command_that_ended_before_it_was_applied_stays_a_warning(
        self, run, events
    ):
        raw = records([new_command(end="14:05:30")], events)
        assert severities(run, raw, "14:05:30", "14:08:00") == ["warning"] * 2


class TestOverdue:
    def test_command_is_overdue_from_the_timeout(self, run):
        raw = records([new_command()], [], [measurement("m", 7900, "14:06:00")])
        before, after = run(raw, "14:06:29"), run(raw, "14:06:30")
        assert discrepancies(before) == set()
        assert discrepancies(after) == {"overdue"}
        assert command(after).severity == "critical"
        assert command(after).state == "requested", "low power proves nothing"

    def test_command_applied_exactly_at_the_timeout_is_in_time(self, run):
        raw = records([new_command()], applied(occurred="14:06:30"))
        assert discrepancies(run(raw, "14:07:00")) == set()

    def test_late_event_can_disprove_that_a_command_was_overdue(self, run):
        """The controller applied it in time, but the event was delayed."""
        delayed = event("e", "command_applied", "14:05:20", received="14:08:00")
        raw = records([new_command()], [delayed])
        assert discrepancies(run(raw, "14:07:59")) == {"overdue"}
        assert discrepancies(run(raw, "14:08:00")) == set()

    def test_command_that_ends_at_the_timeout_is_not_overdue(self, run):
        site = run(records([new_command(end="14:06:30")]))
        assert discrepancies(site) == set()

    def test_overdue_command_stays_critical_after_it_is_applied(self, run):
        late = event("e", "command_applied", "14:07:00")
        site = run(records([new_command()], [late]), "14:08:00")
        assert command(site).severity == "critical"
        assert history(site) == [
            "14:00:00 requested",
            "14:06:30 overdue",
            "14:07:00 applied",
        ]


class TestConflict:
    def test_commands_that_overlap_without_a_replacement(self, run):
        a = new_command("A", end="14:10:00")
        b = new_command("B", 7000, start="14:08:00")
        raw = records([a, b], applied("A"))
        during, after = run(raw, "14:09:00"), run(raw, "14:12:00")
        assert discrepancies(during, "A") == {"conflict"}
        assert discrepancies(during, "B") == {"conflict"}
        assert during.limit_kw is None
        assert after.limit_kw == 7000
        assert "conflict" in discrepancies(after, "B"), (
            "it stays in the history"
        )

    def test_conflict_begins_with_the_first_overlap(self, run):
        b = new_command("B", start="14:06:00")
        c = new_command("C", start="14:07:00")
        raw = records([new_command("A"), b, c], applied("A"))
        assert discrepancies(run(raw, "14:05:59"), "A") == set()
        assert "14:06:00 conflict" in history(run(raw, "14:08:00"), "A")


class TestOutOfSync:
    def test_controller_goes_back_to_the_replaced_command(self, run):
        b = new_command("B", start="14:10:00", replaces_idempotency_key="A")
        events = [
            *applied("A"),
            event("b", "command_applied", "14:10:10", "B"),
            event("back", "command_applied", "14:11:00", "A"),
        ]
        site = run(records([new_command("A"), b], events), "14:11:20")
        assert "14:11:00 out_of_sync" in history(site, "B")

    def test_controller_applies_an_unknown_command(self, run):
        unknown = event("e", "command_applied", "14:05:50", "unknown")
        site = run(records([new_command()], [*applied(), unknown]))
        assert outcomes(site, "e") == ["unknown_command"]
        assert discrepancies(site) == {"out_of_sync"}


class TestUncertainties:
    def test_controller_was_offline_at_the_start(self, run):
        offline = event("off", "controller_disconnected", "14:05:00", None)
        online = event("on", "controller_connected", "14:06:00", None)
        raw = records([new_command()], [offline, online])
        assert "offline_at_start" in uncertainties(run(raw, "14:06:10"))

    def test_controller_was_back_online_before_the_start(self, run):
        offline = event("off", "controller_disconnected", "14:03:00", None)
        online = event("on", "controller_connected", "14:04:00", None)
        raw = records([new_command()], [offline, online])
        assert uncertainties(run(raw, "14:05:00")) == set()

    @pytest.mark.parametrize("ingestion", ["14:00:00", "14:04:30"])
    def test_controller_received_the_command_early(self, run, ingestion):
        early = event("e", "command_retrieved", "14:04:00")
        raw = records([new_command(received=ingestion)], [early])
        (uncertainty,) = command(run(raw, "14:05:10")).uncertainties
        assert uncertainty.code == "delivered_early"
        assert "60 s before" in uncertainty.message

    def test_command_received_after_its_start_is_not_delivered_early(self, run):
        """The clock of the controller is 2 s behind."""
        retrieved = event("e", "command_retrieved", "14:09:58")
        raw = records([new_command(received="14:10:00")], [retrieved])
        assert uncertainties(run(raw, "14:10:30")) == set()

    def test_ended_command_may_still_be_applied(self, run):
        raw = records([new_command()], applied())
        assert "may_still_be_applied" in uncertainties(run(raw, "14:31:00"))

    def test_ended_command_is_not_applied_once_a_newer_one_is(self, run):
        b = new_command("B", start="14:10:00", replaces_idempotency_key="A")
        events = [*applied("A"), event("b", "command_applied", "14:10:10", "B")]
        site = run(records([new_command("A"), b], events), "14:11:00")
        assert uncertainties(site, "A") == set()
