import json
from pathlib import Path
from typing import Any

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    RootModel,
    TypeAdapter,
    ValidationError,
    model_validator,
)

from .domain.records import EventRecord
from .domain.site import Connection

DEFAULT = "default"


class ConfigError(ValueError):
    pass


class _Settings(BaseModel):
    """A setting that is missing, unknown or of the wrong type is an error."""

    model_config = ConfigDict(
        frozen=True, extra="forbid", strict=True, allow_inf_nan=False
    )


class Transitions(RootModel[dict[str, list[str]]]):
    """The states of a command in order, each with those that can follow it.

    For example:

        {"requested": ["accepted"], "accepted": ["applied"], "applied": []}

    A new command has the first state. No state can lead to an earlier one.
    """

    @model_validator(mode="after")
    def _only_moves_forward(self) -> "Transitions":
        if not self.root:
            raise ValueError("there must be at least one state")
        for state, following in self.root.items():
            for other in following:
                if other not in self.root:
                    raise ValueError(f"{other!r} is not in the list of states")
                if self.position(other) < self.position(state):
                    raise ValueError(f"{state!r} leads back to {other!r}")
        return self

    @property
    def first(self) -> str:
        return next(iter(self.root))

    def position(self, state: str) -> int:
        return list(self.root).index(state)

    def is_next(self, state: str, other: str) -> bool:
        """Whether `other` can follow `state` directly."""
        return other in self.root[state]

    def is_later(self, state: str, other: str) -> bool:
        """Whether `other` can follow `state`, directly or indirectly."""
        return any(
            other == following or self.is_later(following, other)
            for following in self.root[state]
            if following != state
        )


class ControllerSettings(_Settings):
    controller_id: str = Field(min_length=1)
    apply_timeout_seconds: float = Field(ge=0)
    """The longest time from `effective_from` to `applied_state`."""
    event_names: dict[str, str]
    """The state or the `Connection` that each event type reports."""
    transitions: Transitions
    applied_state: str
    """The state in which the controller enforces the limit."""

    @model_validator(mode="after")
    def _names_match(self) -> "ControllerSettings":
        states = self.transitions.root.keys()
        if unknown := {*self.event_names.values()} - states - {*Connection}:
            raise ValueError(f"not in transitions: {sorted(unknown)}")
        if self.applied_state not in states - {self.transitions.first}:
            raise ValueError("applied_state must be a state after the first")
        return self

    def meaning_of(self, event: EventRecord) -> str | None:
        return self.event_names.get(event.event_type)


class SiteSettings(_Settings):
    site_id: str = Field(min_length=1)
    name: str | None = None
    telemetry_stale_after_seconds: float = Field(gt=0)
    """From this age, a measurement does not show the current power."""
    power_tolerance_percent: float = Field(ge=0, le=100)
    """Power is over the limit only if it exceeds it by more than this."""
    clock_skew_allowance_seconds: float = Field(ge=0)
    """How much later than its ingestion time an event time can be."""
    controllers: dict[str, ControllerSettings]
    default_controller: ControllerSettings

    def controller(self, controller_id: str) -> ControllerSettings:
        """The default settings if this controller is not in the file."""
        return self.controllers.get(
            controller_id,
            self.default_controller.model_copy(
                update={"controller_id": controller_id}
            ),
        )


class Config:
    """The settings file: a list of sites, each with a list of controllers.

    The site and the controller with the ID "default" have all settings. The
    others have only the settings that are different.
    """

    def __init__(self, raw: dict[str, Any]) -> None:
        try:
            self.labels = TypeAdapter(dict[str, str]).validate_python(
                raw["labels"]
            )
            """The text on the board for each state and discrepancy."""
            sites = _by_id(raw["sites"], "site_id")
            default = sites.pop(DEFAULT)
            controllers = _by_id(default["controllers"], "controller_id")
            default |= {
                "controllers": [],
                "default_controller": controllers[DEFAULT],
            }
            self._default = _site_settings(default)
            self._sites = {
                site_id: _site_settings(default | site)
                for site_id, site in sites.items()
            }
        except KeyError as e:
            raise ConfigError(f"missing: {e}") from e
        except (TypeError, ValidationError) as e:
            raise ConfigError(str(e)) from e

    @classmethod
    def load(cls, path: Path) -> "Config":
        try:
            return cls(json.loads(path.read_text("utf-8")))
        except (OSError, ValueError) as e:
            raise ConfigError(f"{path}: {e}") from e

    def site(self, site_id: str) -> SiteSettings:
        """The default settings if this site is not in the file."""
        default = self._default.model_copy(update={"site_id": site_id})
        return self._sites.get(site_id, default)


def _by_id(blocks: list[dict[str, Any]], id_field: str) -> dict[str, Any]:
    by_id = {block[id_field]: dict(block) for block in blocks}
    if len(by_id) < len(blocks):
        raise ConfigError(f"two entries have the same {id_field}")
    return by_id


def _site_settings(site: dict[str, Any]) -> SiteSettings:
    default = site["default_controller"]
    controllers = {
        controller_id: default | controller
        for controller_id, controller in _by_id(
            site["controllers"], "controller_id"
        ).items()
    }
    return SiteSettings.model_validate(site | {"controllers": controllers})
