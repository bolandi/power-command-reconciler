import json

import pytest

from power_command_reconciler.cli import main
from tests.helpers import SITE, event, stamp


@pytest.fixture
def run_cli(tmp_path, config_data, messy):
    """Run the program on the messy records, and return its exit code."""

    def _run() -> int:
        scenario = {
            "as_of": stamp("14:18:30"),
            "site": {"site_id": SITE},
            **messy,
        }
        (tmp_path / "scenario.json").write_text(json.dumps(scenario))
        (tmp_path / "sites.json").write_text(json.dumps(config_data))
        return main(
            [
                str(tmp_path / "scenario.json"),
                f"--config={tmp_path / 'sites.json'}",
                f"--out={tmp_path / 'out'}",
            ]
        )

    return _run


def test_program_writes_the_board_and_the_current_state(
    run_cli, tmp_path, capsys
):
    assert run_cli() == 0
    assert "<html" in (tmp_path / "out/board.html").read_text()
    result = json.loads((tmp_path / "out/state.json").read_text())
    (state,) = result["sites"]
    assert (state["site_id"], state["as_of"]) == (SITE, stamp("14:18:30"))
    assert capsys.readouterr().err == "", "every record was used"


def test_program_warns_about_a_record_that_was_not_used(run_cli, messy, capsys):
    messy["controller_events"].append(event("odd", "rebooted", "14:07:00"))
    assert run_cli() == 0
    assert "odd was not used: unknown_event" in capsys.readouterr().err


@pytest.mark.parametrize("broken", ["config_data", "messy"])
def test_wrong_file_gives_an_error_message(run_cli, request, capsys, broken):
    data = request.getfixturevalue(broken)
    data[next(iter(data))] = 5
    assert run_cli() == 2
    assert capsys.readouterr().err.startswith("error:")
