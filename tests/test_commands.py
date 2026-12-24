"""Tests of the commands that services and entities send to the mower.

A wrong command or value here starts, stops or misconfigures a real mower, so the complete list of commands is
compared each time. The fake mower only records them.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import contextlib
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import voluptuous as vol
import yaml

from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components import mgc_mower
from custom_components.mgc_mower import button, lawn_mower, number, schedule, switch
from custom_components.mgc_mower.const import DOMAIN

from .common import OTHER_SERIAL, SERIAL, FakeMower

STATUS_REQUEST = ("get_all_props", 1)  # sent after every command to get the new values soon


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    """Skip the pause between a command and the refresh."""

    async def no_sleep(delay: float) -> None:
        return None

    monkeypatch.setattr(asyncio, "sleep", no_sleep)


class Services:
    """Registers the services of the integration and calls them like Home Assistant (schema, then handler)."""

    def __init__(self, *mowers: FakeMower, entities: dict[str, dict[str, Any]] | None = None) -> None:
        self._services: dict[str, tuple[Callable[..., Any], vol.Schema]] = {}
        entities = entities or {}
        hass = SimpleNamespace(
            data={DOMAIN: {"entry": list(mowers)}},
            services=SimpleNamespace(
                has_service=lambda domain, name: name in self._services,
                async_register=lambda domain, name, handler, schema: self._services.update({name: (handler, schema)}),
            ),
            states=SimpleNamespace(
                get=lambda entity_id: (
                    SimpleNamespace(attributes=entities[entity_id]) if entity_id in entities else None
                )
            ),
        )
        asyncio.run(mgc_mower._async_register_services(hass))

    def call(self, name: str, **data: Any) -> None:
        handler, schema = self._services[name]
        asyncio.run(handler(SimpleNamespace(data=schema(data))))


# -- services -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("service", "data", "commands"),
    [
        ("start_full_mow", {}, [("app_state", 1), ("mow_start", 1)]),
        ("stop_mow", {}, [("stop_all_tasks", 1)]),
        ("return_to_dock", {}, [("charge_start", 1)]),
        ("set_mow_height", {"mow_height": 45}, [("param_set", {"cutter_height": 45, "rid_switch": 0})]),
        ("set_voice_volume", {"voice_volume": "30"}, [("volume_ctl", {"volume": 30})]),
        (
            "set_custom_mowing_direction",
            {"mow_direction": 90},
            [("param_set", {"mow_head": 90, "enable_adaptive_head": 0})],
        ),
        (
            "set_custom_mowing_direction",
            {"mow_direction": 90, "enable_custom_direction": False},
            [("param_set", {"mow_head": 90, "enable_adaptive_head": 1})],
        ),
    ],
)
def test_service_commands(service: str, data: dict[str, Any], commands: list[tuple[str, Any]]) -> None:
    mower = FakeMower()
    Services(mower).call(service, **data)
    assert mower.commands == [*commands, STATUS_REQUEST]
    assert mower.refreshes == 1


@pytest.mark.parametrize(
    ("service", "data"),
    [
        ("set_mow_height", {"mow_height": 25}),
        ("set_mow_height", {"mow_height": 75}),
        ("set_mow_height", {"mow_height": 52}),
        ("set_mow_height", {}),
        ("set_voice_volume", {"voice_volume": 101}),
        ("set_custom_mowing_direction", {"mow_direction": 181}),
        ("start_zone_mow", {}),
        ("start_auto_zone_mow", {}),
        ("set_mowing_schedule", {}),
    ],
)
def test_invalid_service_data_is_refused(service: str, data: dict[str, Any]) -> None:
    mower = FakeMower()
    with pytest.raises(vol.Invalid):
        Services(mower).call(service, **data)
    assert mower.commands == []


def test_service_goes_only_to_the_chosen_mower() -> None:
    first, second = FakeMower(), FakeMower(serial_number=OTHER_SERIAL)
    services = Services(first, second, entities={"lawn_mower.second": {"serial_number": OTHER_SERIAL}})

    services.call("start_full_mow", entity_id="lawn_mower.second")
    assert first.commands == []
    assert ("mow_start", 1) in second.commands

    second.commands.clear()
    services.call("start_full_mow", serial_number=[SERIAL])
    assert ("mow_start", 1) in first.commands
    assert second.commands == []


def test_service_without_target_goes_to_all_mowers() -> None:
    first, second = FakeMower(), FakeMower(serial_number=OTHER_SERIAL)
    Services(first, second).call("return_to_dock")
    assert first.commands == second.commands == [("charge_start", 1), STATUS_REQUEST]


def test_unknown_serial_number_is_an_error() -> None:
    mower = FakeMower()
    with pytest.raises(HomeAssistantError, match="No target"):
        Services(mower).call("start_full_mow", serial_number="MGC-TEST-9999")
    assert mower.commands == []


@pytest.mark.xfail(
    raises=AssertionError,
    strict=True,
    reason="_resolve_target_coordinators: a target that names no known mower counts as no target, so the command goes "
    "to all mowers of the account (unavailable entities have no serial_number attribute, devices are never looked up)",
)
@pytest.mark.parametrize(
    ("target", "entities"),
    [
        ({"entity_id": "lawn_mower.second"}, {}),
        ({"entity_id": "lawn_mower.second"}, {"lawn_mower.second": {}}),
        ({"device_id": ["device-of-the-second-mower"]}, {}),
    ],
    ids=["unknown entity", "unavailable entity", "device"],
)
def test_unresolved_target_does_not_start_all_mowers(
    target: dict[str, Any], entities: dict[str, dict[str, Any]]
) -> None:
    first, second = FakeMower(), FakeMower(serial_number=OTHER_SERIAL)
    with contextlib.suppress(HomeAssistantError):  # an error is fine, a command to another mower is not
        Services(first, second, entities=entities).call("start_full_mow", **target)
    assert first.commands == []


# -- services.yaml: what the Home Assistant UI offers and sends ----------------------------------------


def service_fields(service: str) -> dict[str, Any]:
    """Return the fields of a service as described for the UI."""
    return yaml.safe_load((Path(mgc_mower.__file__).parent / "services.yaml").read_text())[service]["fields"]


@pytest.mark.xfail(
    raises=vol.Invalid,
    strict=True,
    reason='the dropdown in services.yaml sends texts ("50"), the schema of set_mow_height accepts only numbers',
)
def test_every_offered_mow_height_is_accepted() -> None:
    mower = FakeMower()
    services = Services(mower)
    for option in service_fields("set_mow_height")["mow_height"]["selector"]["select"]["options"]:
        services.call("set_mow_height", mow_height=option)
        assert mower.commands[-2] == ("param_set", {"cutter_height": int(option), "rid_switch": 0})


def test_schedule_example_works() -> None:
    mower = FakeMower()
    example = yaml.safe_load(service_fields("set_mowing_schedule")["entries"]["example"])
    Services(mower).call("set_mowing_schedule", entries=example)
    assert [item["week"] for item in mower.commands[0][1]["value"]] == [1, 3, 5]


# -- schedule service ---------------------------------------------------------------------------------


def test_schedule_service_accepts_texts_and_an_empty_end() -> None:
    mower = FakeMower()
    Services(mower).call(
        "set_mowing_schedule",
        entries=[
            {"weekday": "mon", "start": "17:00", "end": "19:30", "cutter_height": "55", "direction": "cross"},
            {"weekdays": ["wed", "fri"], "start": "08:15", "end": "", "cutter_height": 40},
        ],
    )
    (name, data), status_request = mower.commands
    assert (name, status_request) == ("mow_regular", STATUS_REQUEST)
    keys = ("week", "start_time", "end_time", "cutter_height", "cutter_direction")
    assert [tuple(item[key] for key in keys) for item in data["value"]] == [
        (1, 61200, 70200, 55, 3),
        (3, 29700, -1, 40, 1),
        (5, 29700, -1, 40, 1),
    ]


def test_schedule_service_accepts_the_entries_of_the_sensor() -> None:
    """The attribute `entries` can be saved and sent back without changing the plan."""
    first, second = FakeMower(), FakeMower()
    Services(first).call(
        "set_mowing_schedule",
        entries=[
            {"weekday": "tue", "start": "10:00", "end": "12:00", "cutter_height": 60, "direction": "parallel"},
            {"weekday": "sat", "start": "09:00", "cutter_height": 30, "direction": "cross"},
        ],
    )
    sent = first.commands[0]
    Services(second).call("set_mowing_schedule", entries=schedule.schedule_entries({"appointment": sent[1]}))
    assert second.commands[0] == sent


@pytest.mark.parametrize(
    ("changes", "error"),
    [
        ({"end": "16:00"}, ServiceValidationError),
        ({"cutter_height": 52}, ServiceValidationError),
        ({"weekday": None}, ServiceValidationError),
        ({"cutter_height": 75}, vol.Invalid),
        ({"weekday": "monday"}, vol.Invalid),
        ({"weekdays": ["tue"]}, vol.Invalid),  # together with weekday: unclear which one is meant
        ({"start": "25:00"}, vol.Invalid),
        ({"start": None}, vol.Invalid),
        ({"cutter_height": None}, vol.Invalid),
        ({"direction": "diagonal"}, vol.Invalid),
    ],
)
def test_invalid_schedule_leaves_the_mower_alone(changes: dict[str, Any], error: type[Exception]) -> None:
    mower = FakeMower()
    valid = {"weekday": "mon", "start": "17:00", "end": "19:00", "cutter_height": 55}
    broken = {key: value for key, value in (valid | changes).items() if value is not None}
    with pytest.raises(error):
        Services(mower).call("set_mowing_schedule", entries=[valid, broken])
    assert mower.commands == []


# -- zone services ------------------------------------------------------------------------------------

ZONES = {
    "_area_definition": {
        "custom_areas": [{"id": 100, "name": "Back lawn"}, {"id": 101, "name": "Front"}, {"name": "No id"}],
        "region_areas": [
            {"id": 1, "name": "Front area", "x": 120, "y": -40},
            {"id": 2, "name": "Side", "x": 7, "y": 8},
            {"id": 3, "name": "No point"},
        ],
    }
}


@pytest.mark.parametrize(
    ("selector", "ids"),
    [
        (100, [100]),
        ("100", [100]),
        ("front", [101]),
        ("101, BACK LAWN", [101, 100]),
        (["Front", 100, "101"], [101, 100]),  # each zone once, in the given order
    ],
)
def test_manual_zones_by_id_and_name(selector: Any, ids: list[int]) -> None:
    mower = FakeMower(ZONES)
    Services(mower).call("start_zone_mow", zones=selector)
    assert mower.commands == [("custom_area_mow_start", {"id": ids}), STATUS_REQUEST]


@pytest.mark.parametrize(
    ("selector", "points"),
    [(1, [[120, -40]]), ("side, front area", [[7, 8], [120, -40]]), ([2, "Side"], [[7, 8]])],
)
def test_auto_zones_send_their_points(selector: Any, points: list[list[int]]) -> None:
    mower = FakeMower(ZONES)
    Services(mower).call("start_auto_zone_mow", auto_zones=selector)
    assert mower.commands == [("region_mow_start", {"points": points}), STATUS_REQUEST]


@pytest.mark.parametrize(
    ("service", "data"),
    [
        ("start_zone_mow", {"zones": "Meadow"}),
        ("start_zone_mow", {"zones": "Side"}),  # an auto-zone
        ("start_zone_mow", {"zones": "No id"}),
        ("start_zone_mow", {"zones": " , "}),
        ("start_auto_zone_mow", {"auto_zones": 100}),  # a manual zone
        ("start_auto_zone_mow", {"auto_zones": "No point"}),
    ],
)
def test_unknown_zone_starts_nothing(service: str, data: dict[str, Any]) -> None:
    # An empty zone list must never reach the mower, it might mow everything.
    mower = FakeMower(ZONES)
    with pytest.raises(HomeAssistantError, match="No matching"):
        Services(mower).call(service, **data)
    assert mower.commands == []


# -- entities -----------------------------------------------------------------------------------------


def number_entity(key: str, mower: FakeMower) -> number.HandwiseNumberEntity:
    (description,) = [item for item in number.NUMBERS if item.key == key]
    return number.HandwiseNumberEntity(mower, description)


@pytest.mark.parametrize(("hours", "minutes"), [(0, 0), (1, 60), (2.7, 162), (0.1, 6), (12, 720)])
def test_rain_wait_time_is_sent_in_minutes(hours: float, minutes: int) -> None:
    mower = FakeMower()
    asyncio.run(number_entity("rain_wait_time_setting", mower).async_set_native_value(hours))
    assert mower.commands == [("mow_delay", minutes), STATUS_REQUEST]
    assert type(mower.commands[0][1]) is int


def test_rain_wait_time_reads_back_every_value_it_can_send() -> None:
    mower = FakeMower()
    entity = number_entity("rain_wait_time_setting", mower)
    for tenths in range(121):
        mower.commands.clear()
        asyncio.run(entity.async_set_native_value(tenths / 10))
        mower.reported_state = {"mow_delay_time": mower.commands[0][1]}
        assert entity.native_value == pytest.approx(tenths / 10)


@pytest.mark.parametrize("state", [{}, {"mow_delay_time": None}, {"mow_delay_time": "60"}])
def test_rain_wait_time_without_a_usable_report_is_unknown(state: dict[str, Any]) -> None:
    assert number_entity("rain_wait_time_setting", FakeMower(state)).native_value is None


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("rain_wait_time_setting", -0.1),
        ("rain_wait_time_setting", 12.1),
        ("mow_height_setting", 25),
        ("mow_height_setting", 75),
        ("mow_height_setting", 52),
    ],
)
def test_number_outside_the_limits_is_refused(key: str, value: float) -> None:
    mower = FakeMower()
    with pytest.raises(ValueError):
        asyncio.run(number_entity(key, mower).async_set_native_value(value))
    assert mower.commands == []


def test_mow_height_number() -> None:
    mower = FakeMower({"cutter_height": 40})
    entity = number_entity("mow_height_setting", mower)
    assert entity.native_value == 40
    asyncio.run(entity.async_set_native_value(55.0))
    assert mower.commands == [("param_set", {"cutter_height": 55, "rid_switch": 0}), STATUS_REQUEST]


def test_rain_detection_switch_sends_a_plain_number() -> None:
    # The object {"switch", "continue_time"} of other models turns rain detection off on MGC mowers.
    mower = FakeMower()
    entity = switch.HandwiseSwitchEntity(mower, switch.SWITCHES[0])
    asyncio.run(entity.async_turn_on())
    asyncio.run(entity.async_turn_off())
    assert mower.commands == [("ctl_rainer", 1), STATUS_REQUEST, ("ctl_rainer", 0), STATUS_REQUEST]
    assert type(mower.commands[0][1]) is int


@pytest.mark.parametrize(
    ("value", "is_on"), [(1, True), ("1", True), (True, True), (0, False), ("0", False), (None, False)]
)
def test_rain_detection_switch_state(value: Any, is_on: bool) -> None:
    entity = switch.HandwiseSwitchEntity(FakeMower({"rainer_ctl": value}), switch.SWITCHES[0])
    assert entity.is_on is is_on


START = [("app_state", 1), ("mow_start", 1), STATUS_REQUEST]
PAUSE = [("mow_pause", 1), STATUS_REQUEST]
DOCK = [("charge_start", 1), STATUS_REQUEST]


@pytest.mark.parametrize(
    ("method", "commands"), [("async_start_mowing", START), ("async_pause", PAUSE), ("async_dock", DOCK)]
)
def test_lawn_mower_commands(method: str, commands: list[tuple[str, Any]]) -> None:
    mower = FakeMower()
    asyncio.run(getattr(lawn_mower.HandwiseLawnMowerEntity(mower), method)())
    assert mower.commands == commands


@pytest.mark.parametrize(
    ("key", "commands"), [("start_full_mow", START), ("pause_mow", PAUSE), ("return_to_dock", DOCK)]
)
def test_button_commands(key: str, commands: list[tuple[str, Any]]) -> None:
    mower = FakeMower()
    (description,) = [item for item in button.BUTTONS if item.key == key]
    asyncio.run(button.HandwiseButtonEntity(mower, description).async_press())
    assert mower.commands == commands
