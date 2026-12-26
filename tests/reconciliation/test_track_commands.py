import pytest

from tests.helpers import (
    OTHER_CONTROLLER,
    applied,
    command,
    discrepancies,
    event,
    history,
    new_command,
    outcomes,
    records,
    stamp,
    uncertainties,
)


def effective(site, key="A") -> str:
    c = command(site, key)
    return f"{c.effective_from:%H:%M} to {c.effective_until:%H:%M}"


class TestCreateCommands:
    @pytest.mark.parametrize(
        ("clock", "limit"),
        [
            ("14:04:59", None),
            ("14:05:00", 8000),
            ("14:29:59", 8000),
            ("14:30:00", None),
        ],
    )
    def test_effective_interval_excludes_expires_at(self, run, clock, limit):
        assert run(records([new_command()]), clock).limit_kw == limit

    def test_effective_interval_does_not_begin_before_received_at(self, run):
        site = run(records([new_command(received="14:12:00")]))
        assert effective(site) == "14:12 to 14:30"

    def test_different_content_with_the_same_key_is_a_conflict(self, run):
        other = new_command(limit=5000, received="14:00:05", request_id="other")
        site = run(records([new_command(), other], applied()), "14:06:00")
        assert discrepancies(site) == {"conflict"}
        assert len(command(site).records) == 2, "both are in the state"
        assert site.limit_kw is None, "and no limit is selected"

    @pytest.mark.parametrize("ids", [("r1", "r2"), ("r2", "r1")])
    def test_lowest_limit_is_first_with_the_same_ingestion_time(self, run, ids):
        high = new_command(limit=8000, request_id=ids[0])
        low = new_command(limit=7000, request_id=ids[1])
        first = command(run(records([high, low]))).record
        assert first.target_max_power_kw == 7000


class TestReplacements:
    def test_old_command_ends_when_the_new_one_starts(self, run):
        new = new_command("B", start="14:15:00", replaces_idempotency_key="A")
        site = run(records([new_command("A"), new]))
        assert effective(site, "A") == "14:05 to 14:15"

    def test_text_of_the_key_does_not_matter(self, run):
        """Here 'job:v1' replaces 'job:v2'."""
        old = new_command("job:v2", 8000)
        new = new_command(
            "job:v1", 7000, "14:10:00", replaces_idempotency_key="job:v2"
        )
        assert run(records([old, new]), "14:10:00").limit_kw == 7000

    @pytest.mark.parametrize("clock", ["14:12:00", "14:22:00"])
    def test_replacement_can_be_replaced_before_it_starts(self, run, clock):
        b = new_command("B", 7000, "14:20:00", replaces_idempotency_key="A")
        c = new_command("C", 6000, "14:10:00", replaces_idempotency_key="B")
        assert run(records([new_command("A"), b, c]), clock).limit_kw == 6000

    def test_old_command_does_not_come_back_when_the_new_one_ends(self, run):
        new = new_command(
            "B", 7000, "14:10:00", "14:15:00", replaces_idempotency_key="A"
        )
        site = run(records([new_command("A"), new], applied("A")), "14:20:00")
        assert site.limit_kw is None

    def test_command_replaced_at_its_start_is_never_effective(self, run):
        new = new_command("B", replaces_idempotency_key="A")
        site = run(records([new_command("A"), new]), "14:20:00")
        assert command(site, "A").severity == "inactive"
        assert discrepancies(site, "A") == set()

    def test_command_of_another_controller_cannot_be_replaced(self, run):
        old = new_command("A", controller_id=OTHER_CONTROLLER)
        new = new_command("B", 7000, "14:10:00", replaces_idempotency_key="A")
        site = run(records([old, new]), "14:10:00")
        assert effective(site, "A") == "14:05 to 14:30"
        assert "replaces_unknown_command" in uncertainties(site, "B")

    @pytest.mark.parametrize("target", ["A", "B"])
    def test_circular_replacement_is_a_conflict(self, run, target):
        a = new_command("A", replaces_idempotency_key=target)
        b = new_command("B", start="14:20:00", replaces_idempotency_key="A")
        site = run(records([a, b]), "14:06:00")
        assert discrepancies(site, "A") == {"conflict"}

    def test_circular_replacement_stays_a_conflict_when_replaced(self, run):
        a = new_command("A", replaces_idempotency_key="B")
        b = new_command("B", replaces_idempotency_key="A")
        c = new_command("C", start="14:04:00", replaces_idempotency_key="B")
        site = run(records([a, b, c]), "14:06:00")
        assert discrepancies(site, "B") == {"conflict"}
        assert site.limit_kw is None


class TestApplyEvents:
    def test_events_are_applied_in_the_order_of_their_event_time(self, run):
        first, *rest = applied()
        late = first | {"received_at": stamp("14:05:50")}
        site = run(records([new_command()], [*rest, late]), "14:06:00")
        assert history(site) == [
            "14:00:00 requested",
            "14:05:01 retrieved",
            "14:05:02 accepted",
            "14:05:20 applied",
        ]

    def test_skipped_step_is_accepted_and_uncertain(self, run):
        skipped = event("e", "command_applied", "14:05:10")
        site = run(records([new_command()], [skipped]), "14:06:00")
        assert command(site).state == "applied"
        assert "unexpected_step" in uncertainties(site)

    def test_command_never_moves_backwards(self, run):
        back = event("e", "command_retrieved", "14:05:40")
        site = run(records([new_command()], [*applied(), back]))
        assert command(site).state == "applied"
        assert "unexpected_step" in uncertainties(site)

    def test_applied_reported_more_than_once_is_uncertain(self, run):
        again = event("again", "command_applied", "14:05:50")
        site = run(records([new_command()], [*applied(), again]))
        assert "applied_again" in uncertainties(site)

    def test_unknown_event_type_changes_nothing(self, run):
        odd = event("odd", "command_exploded", "14:05:50")
        site = run(records([new_command()], [*applied(), odd]))
        assert outcomes(site, "odd") == ["unknown_event"]
        assert command(site).severity == "ok"

    def test_event_names_come_from_the_settings(self, run):
        names = {"FETCH": "retrieved", "ACK": "accepted", "DONE": "applied"}
        events = [event(name, name, "14:05:01") for name in names]
        site = run(records([new_command()], events), event_names=names)
        assert command(site).state == "applied"

    def test_connection_is_the_last_one_by_event_time(self, run):
        offline = event("off", "controller_disconnected", "14:04:00", None)
        online = event("on", "controller_connected", "14:06:00", None)
        (controller,) = run(records(events=[online, offline])).controllers
        assert controller.connection == "connected"
        assert f"{controller.connection_reported_at:%H:%M}" == "14:06"
