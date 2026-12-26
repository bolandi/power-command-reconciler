import argparse
import json
import sys
from pathlib import Path

from .board import SiteTimeline, render_board
from .config import Config, ConfigError
from .domain.records import Outcome
from .reconciliation import timeline
from .scenario import Scenario, ScenarioError


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Show the state of the power commands of a site."
    )
    parser.add_argument(
        "scenarios",
        type=Path,
        nargs="+",
        metavar="scenario",
        help="the records of one site, as JSON",
    )
    parser.add_argument(
        "--config", type=Path, required=True, help="the settings, as JSON"
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("output"),
        help="the output directory (default: output)",
    )
    args = parser.parse_args(argv)

    try:
        config = Config.load(args.config)
        sites = [_load_site(path, config) for path in args.scenarios]
        args.out.mkdir(parents=True, exist_ok=True)
        board, state = args.out / "board.html", args.out / "state.json"
        board.write_text(render_board(sites, config.labels), "utf-8")
        state.write_text(_to_json(sites), "utf-8")
    except (ConfigError, ScenarioError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    print(f"Wrote {board} and {state}")
    _print_warnings(sites)
    return 0


def _load_site(path: Path, config: Config) -> SiteTimeline:
    scenario = Scenario.load(path)
    settings = config.site(scenario.site.site_id)
    return SiteTimeline(
        states=timeline(scenario.records, settings, scenario.as_of),
        baseline_power_kw=scenario.site.baseline_power_kw,
    )


def _to_json(sites: list[SiteTimeline]) -> str:
    states = [
        {
            "baseline_power_kw": site.baseline_power_kw,
            **site.current.model_dump(mode="json"),
        }
        for site in sites
    ]
    return json.dumps({"sites": states}, indent=2, ensure_ascii=False) + "\n"


def _print_warnings(sites: list[SiteTimeline]) -> None:
    for site in sites:
        for r in site.current.record_outcomes:
            if r.outcome not in (Outcome.USED, Outcome.DUPLICATE):
                print(
                    f"warning: {site.current.name}: {r.kind} {r.record_id} "
                    f"was not used: {r.outcome}",
                    file=sys.stderr,
                )
