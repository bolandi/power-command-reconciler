import json
from dataclasses import dataclass
from importlib.resources import files
from itertools import pairwise
from typing import Any

from ..domain.command import Severity
from ..domain.site import SiteState

NOT_ON_THE_BOARD: dict[str, Any] = {
    "record_outcomes": True,
    "controllers": {"__all__": {"commands": {"__all__": {"uncertainties"}}}},
}


@dataclass(frozen=True)
class SiteTimeline:
    states: list[SiteState]
    """Sorted by time. The last one is the current state."""
    baseline_power_kw: float | None

    @property
    def current(self) -> SiteState:
        return self.states[-1]


def render_board(sites: list[SiteTimeline], labels: dict[str, str]) -> str:
    """Create one HTML page with all its data. The most urgent site is first."""
    data = {
        "labels": labels,
        "severities": list(Severity),
        "sites": [
            {
                "name": site.current.name,
                "baseline_power_kw": site.baseline_power_kw,
                "states": [
                    state.model_dump(mode="json", exclude=NOT_ON_THE_BOARD)
                    for state in _visible_changes(site.states)
                ],
            }
            for site in sorted(
                sites, key=lambda s: (s.current.severity.rank, s.current.name)
            )
        ],
    }
    # Without "<", text from a record cannot close the script element.
    text = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
    package = files(__package__)
    page = (package / "board.html").read_text("utf-8")
    for name in ("board.css", "board.js"):
        code = (package / name).read_text("utf-8")
        page = page.replace(f"/* {name} */", code)
    return page.replace("__DATA__", text)


def _visible_changes(states: list[SiteState]) -> list[SiteState]:
    """The states that look different from the one before, and the last one."""

    def visible(state: SiteState) -> tuple[object, ...]:
        return (
            state.severity,
            state.current_power and state.current_power.stale,
            state.measurements,
            [
                (c.connection, [(x.severity, x.history) for x in c.commands])
                for c in state.controllers
            ],
        )

    changes = [
        after
        for before, after in pairwise(states)
        if after is states[-1] or visible(before) != visible(after)
    ]
    return [states[0], *changes]
