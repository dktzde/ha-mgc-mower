"""Small stand-ins for the Home Assistant names the integration imports.

They only offer what the integration uses, so the tests run in a second without installing Home Assistant.
An ImportError "cannot import name ... from homeassistant..." means the integration uses a new name: add it here.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, time
from enum import Enum, IntFlag
import re
import sys
import types
from typing import Any, Generic, TypeVar

import voluptuous as vol

_T = TypeVar("_T")


# -- core ---------------------------------------------------------------------------------------------


class HomeAssistantError(Exception):
    """homeassistant.exceptions.HomeAssistantError."""


class ServiceValidationError(HomeAssistantError):
    """homeassistant.exceptions.ServiceValidationError."""


class ConfigEntryNotReady(HomeAssistantError):
    """homeassistant.exceptions.ConfigEntryNotReady."""


class UpdateFailed(HomeAssistantError):
    """homeassistant.helpers.update_coordinator.UpdateFailed."""


class HomeAssistant:
    """Only used as a type."""


class ConfigEntry:
    """Only used as a type."""


# -- entities -----------------------------------------------------------------------------------------


@dataclass(frozen=True, kw_only=True)
class EntityDescription:
    """One description class for all platforms, with the fields the integration sets."""

    key: str
    name: str | None = None
    translation_key: str | None = None
    device_class: str | None = None
    state_class: str | None = None
    options: list[str] | None = None
    native_unit_of_measurement: str | None = None
    native_min_value: float | None = None
    native_max_value: float | None = None
    native_step: float | None = None
    mode: str | None = None


class Entity:
    """Base class of all platform entities."""


class DataUpdateCoordinator(Generic[_T]):
    """Only used as a base class; the tests use a fake coordinator."""


class CoordinatorEntity(Generic[_T]):
    """Entity that reads its state from a coordinator."""

    def __init__(self, coordinator: Any) -> None:
        self.coordinator = coordinator


class _AnyMember(type):
    """Enum stand-in whose values do not matter for the tests (units, device classes)."""

    def __getattr__(cls, name: str) -> str:
        if name.startswith("_"):
            raise AttributeError(name)
        return name.lower()


class AnyEnum(metaclass=_AnyMember):
    """Every member exists."""


class LawnMowerActivity(Enum):
    """homeassistant.components.lawn_mower.LawnMowerActivity."""

    ERROR = "error"
    PAUSED = "paused"
    MOWING = "mowing"
    DOCKED = "docked"
    RETURNING = "returning"


class LawnMowerEntityFeature(IntFlag):
    """homeassistant.components.lawn_mower.LawnMowerEntityFeature."""

    START_MOWING = 1
    PAUSE = 2
    DOCK = 4


# -- storage ------------------------------------------------------------------------------------------


class Store:
    """homeassistant.helpers.storage.Store that keeps the files in hass.storage and saves at once."""

    def __init__(self, hass: Any, version: int, key: str) -> None:
        self._hass = hass
        self._key = key

    async def async_load(self) -> Any:
        """Return the saved data, None without a file; a stored exception is raised."""
        data = self._hass.storage.get(self._key)
        if isinstance(data, Exception):
            raise data
        return data

    def async_delay_save(self, data_func: Any, delay: float = 0) -> None:
        """Save without the delay."""
        self._hass.storage[self._key] = data_func()


# -- helpers.config_validation (same results as Home Assistant for the inputs used here) --------------


def cv_string(value: Any) -> str:
    """cv.string."""
    if value is None or isinstance(value, (list, dict)):
        raise vol.Invalid("value should be a string")
    return str(value)


def cv_boolean(value: Any) -> bool:
    """cv.boolean."""
    if isinstance(value, bool):
        return value
    text = str(value).lower().strip()
    if text in {"1", "true", "yes", "on", "enable"}:
        return True
    if text in {"0", "false", "no", "off", "disable"}:
        return False
    raise vol.Invalid(f"invalid boolean value {value}")


def cv_entity_id(value: Any) -> str:
    """cv.entity_id."""
    text = cv_string(value).lower()
    if re.fullmatch(r"[a-z0-9_]+\.[a-z0-9_]+", text):
        return text
    raise vol.Invalid(f"Entity ID {value} is an invalid entity ID")


def cv_ensure_list(value: Any) -> list[Any]:
    """cv.ensure_list."""
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def cv_time(value: Any) -> time:
    """cv.time: a time object, "HH:MM" or "HH:MM:SS"."""
    if isinstance(value, time):
        return value
    try:
        parts = [int(part) for part in value.split(":")]
        if len(parts) not in (2, 3):
            raise ValueError
        return time(*parts)
    except (AttributeError, ValueError) as err:
        raise vol.Invalid(f"Invalid time specified: {value}") from err


# -- registries and groups -----------------------------------------------------------------------------


def expand_entity_ids(hass: Any, entity_ids: list[str]) -> list[str]:
    """helpers.group.expand_entity_ids: replace groups by their members, groups that do not exist by nothing."""
    found: list[str] = []
    for entity_id in entity_ids:
        if entity_id.startswith("group."):
            state = hass.states.get(entity_id)
            found += expand_entity_ids(hass, state.attributes["entity_id"]) if state else []
        else:
            found.append(entity_id)
    return found


# -- util.dt ------------------------------------------------------------------------------------------


def dt_now() -> datetime:
    """dt_util.now; tests that depend on the time zone replace it."""
    return datetime.now(UTC)


def dt_as_local(value: datetime) -> datetime:
    """dt_util.as_local; the tests pass times that are already local."""
    return value


def _unused(*args: Any, **kwargs: Any) -> Any:
    raise AssertionError("This Home Assistant function is not available in the tests")


def _platform(name: str, *extra: str) -> dict[str, Any]:
    """Return the names of one entity platform module, e.g. SwitchEntity and SwitchEntityDescription."""
    return {f"{name}Entity": Entity, f"{name}EntityDescription": EntityDescription} | dict.fromkeys(extra, AnyEnum)


_MODULES: dict[str, dict[str, Any]] = {
    "homeassistant": {},
    "homeassistant.components": {},
    "homeassistant.components.binary_sensor": _platform("BinarySensor", "BinarySensorDeviceClass"),
    "homeassistant.components.button": _platform("Button"),
    "homeassistant.components.lawn_mower": _platform("LawnMower")
    | {"LawnMowerActivity": LawnMowerActivity, "LawnMowerEntityFeature": LawnMowerEntityFeature},
    "homeassistant.components.number": _platform("Number", "NumberMode"),
    "homeassistant.components.persistent_notification": {"async_create": _unused},
    "homeassistant.components.sensor": _platform("Sensor", "SensorDeviceClass", "SensorStateClass"),
    "homeassistant.components.switch": _platform("Switch"),
    "homeassistant.config_entries": {"ConfigEntry": ConfigEntry},
    "homeassistant.const": {
        "PERCENTAGE": "%",
        "UnitOfArea": AnyEnum,
        "UnitOfTime": AnyEnum,
        "__version__": "2026.12.0",
    },
    "homeassistant.core": {"HomeAssistant": HomeAssistant, "callback": lambda func: func},
    "homeassistant.exceptions": {
        "ConfigEntryNotReady": ConfigEntryNotReady,
        "HomeAssistantError": HomeAssistantError,
        "ServiceValidationError": ServiceValidationError,
    },
    "homeassistant.helpers": {},
    "homeassistant.helpers.aiohttp_client": {"async_get_clientsession": _unused},
    "homeassistant.helpers.area_registry": {"async_get": lambda hass: hass.area_registry},
    "homeassistant.helpers.config_validation": {
        "boolean": cv_boolean,
        "ensure_list": cv_ensure_list,
        "entity_id": cv_entity_id,
        "string": cv_string,
        "time": cv_time,
    },
    "homeassistant.helpers.device_registry": {"DeviceInfo": dict, "async_get": lambda hass: hass.device_registry},
    "homeassistant.helpers.entity_platform": {"AddEntitiesCallback": Any},
    "homeassistant.helpers.entity_registry": {
        "async_entries_for_config_entry": _unused,
        "async_get": lambda hass: hass.entity_registry,
    },
    "homeassistant.helpers.floor_registry": {"async_get": lambda hass: hass.floor_registry},
    "homeassistant.helpers.group": {"expand_entity_ids": expand_entity_ids},
    "homeassistant.helpers.label_registry": {"async_get": lambda hass: hass.label_registry},
    "homeassistant.helpers.storage": {"Store": Store},
    "homeassistant.helpers.update_coordinator": {
        "CoordinatorEntity": CoordinatorEntity,
        "DataUpdateCoordinator": DataUpdateCoordinator,
        "UpdateFailed": UpdateFailed,
    },
    "homeassistant.loader": {"async_get_integration": _unused},
    "homeassistant.util": {},
    "homeassistant.util.dt": {"as_local": dt_as_local, "now": dt_now},
}


def install() -> None:
    """Register the stand-ins, also when a real Home Assistant is installed."""
    for name, attributes in _MODULES.items():
        module = types.ModuleType(name)
        module.__path__ = []  # type: ignore[attr-defined]  # allows "import package.submodule"
        for key, value in attributes.items():
            setattr(module, key, value)
        sys.modules[name] = module
    for name in _MODULES:
        parent, _, child = name.rpartition(".")
        if parent:
            setattr(sys.modules[parent], child, sys.modules[name])
