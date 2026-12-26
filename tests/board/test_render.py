import json

import pytest

from power_command_reconciler.board import SiteTimeline, render_board
from tests.helpers import event, new_command, records


@pytest.fixture
def board(config_data):
    """The data on the board. Each argument has the states of one site."""

    def _board(*sites) -> dict:
        timelines = [SiteTimeline(states, None) for states in sites]
        page = render_board(timelines, config_data["labels"])
        _, _, rest = page.partition('id="data">')
        return json.loads(rest.partition("</script>")[0])

    return _board


def test_most_urgent_site_comes_first(board, run):
    quiet = run(records()).model_copy(update={"name": "quiet"})
    urgent = run(records([new_command()])).model_copy(update={"name": "urgent"})
    sites = board([quiet], [urgent])["sites"]
    assert [site["name"] for site in sites] == ["urgent", "quiet"]


def test_timeline_has_only_the_states_that_look_different(board, run):
    online = event("on", "controller_connected", "14:01:00", None)
    again = event("again", "controller_connected", "14:02:00", None)
    raw = records([new_command()], [online, again])
    clocks = ["14:00:00", "14:01:00", "14:02:00", "14:05:00", "14:05:30"]
    (site,) = board([run(raw, clock) for clock in clocks])["sites"]
    assert [state["as_of"][11:19] for state in site["states"]] == [
        "14:00:00",  # requested
        "14:01:00",  # online. The second report at 14:02:00 changes nothing
        "14:05:00",  # the command starts
        "14:05:30",  # nothing changes, but it is the last state
    ]


def test_text_in_a_record_cannot_run_as_code(board, run):
    attack = "</script><script>alert(1)</script>"
    (site,) = board([run(records([new_command(attack)]))])["sites"]
    (command,) = site["states"][0]["controllers"][0]["commands"]
    assert command["records"][0]["idempotency_key"] == attack
