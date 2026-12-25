"""Tests of the commands that services and entities send to the mower.

A wrong command or value here starts, stops or misconfigures a real mower, so the complete list of commands is
compared each time. The fake mower only records them.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import voluptuous as vol
import yaml

from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components import mgc_mower
from custom_components.mgc_mower import button, lawn_mower, number, schedule, switch
from custom_components.mgc_mower.api import HandwiseGenieApiError
from custom_components.mgc_mower.const import DOMAIN

from .common import OTHER_SERIAL, SERIAL, FakeMower, FakeRegistries

STATUS_REQUEST = ("get_all_props", 1)  # sent after every command to get the new values soon


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    """Skip the pause between a command and the refresh."""

    async def no_sleep(delay: float) -> None:
        return None

    monkeypatch.setattr(asyncio, "sleep", no_sleep)


class Services:
    """Registers the services of the integration and calls them like Home Assistant (schema, then handler)."""

    def __init__(self, *mowers: FakeMower, groups: dict[str, list[str]] | None = None) -> None:
        self._services: dict[str, tuple[Callable[..., Any], vol.Schema]] = {}
        self.registries = FakeRegistries(*mowers)
        groups = groups or {}
        hass = SimpleNamespace(
            data={DOMAIN: {"entry": list(mowers)}},
            services=SimpleNamespace(
                has_service=lambda domain, name: name in self._services,
                async_register=lambda domain, name, handler, schema: self._services.update({name: (handler, schema)}),
            ),
            states=SimpleNamespace(  # only groups: the mowers are unavailable and have no attributes
                get=lambda entity_id: (
                    SimpleNamespace(attributes={"entity_id": groups[entity_id]}) if entity_id in groups else None
                )
            ),
            **self.registries.as_hass_attributes(),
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
        ("set_mow_height", {"mow_height": 50.4}),
        ("set_mow_height", {"mow_height": "25"}),
        ("set_mow_height", {"mow_height": "52"}),
        ("set_mow_height", {"mow_height": "50.4"}),
        ("set_mow_height", {"mow_height": "high"}),
        ("set_mow_height", {"mow_height": "nan"}),
        ("set_mow_height", {"mow_height": ""}),
        ("set_mow_height", {"mow_height": None}),
        ("set_mow_height", {"mow_height": True}),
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


# -- targets: which mower a service call reaches --------------------------------------------------------


def started(target: dict[str, Any], change: Callable[[FakeRegistries], Any] | None = None) -> list[int]:
    """Start two mowers with this target and return the numbers of those that got the command."""
    mowers = (FakeMower(), FakeMower(serial_number=OTHER_SERIAL))
    services = Services(
        *mowers,
        groups={
            "group.second": ["lawn_mower.mower_2"],
            "group.nested": ["group.second"],
            "group.mixed": ["light.lamp", "lawn_mower.mower_2"],
            "group.empty": [],
            "group.with_missing_group": ["lawn_mower.mower_1", "group.unknown"],
            "group.circle": ["group.circle_back"],
            "group.circle_back": ["group.circle", "lawn_mower.mower_2"],
        },
    )
    if change:
        change(services.registries)
    try:
        services.call("start_full_mow", **target)
    except HomeAssistantError:
        assert [mower.commands for mower in mowers] == [[], []]  # an error means that nothing was sent at all
        raise
    return [number for number, mower in enumerate(mowers, start=1) if ("mow_start", 1) in mower.commands]


def test_service_without_target_goes_to_all_mowers() -> None:
    assert started({}) == [1, 2]


@pytest.mark.parametrize(
    ("target", "numbers"),
    [
        ({"serial_number": SERIAL}, [1]),
        ({"serial_number": [OTHER_SERIAL]}, [2]),
        ({"entity_id": "lawn_mower.mower_2"}, [2]),
        ({"entity_id": ["sensor.mower_2_battery"]}, [2]),
        ({"entity_id": ["lawn_mower.mower_1", "lawn_mower.mower_2"]}, [1, 2]),
        ({"entity_id": "group.nested"}, [2]),
        ({"entity_id": "group.circle"}, [2]),
        ({"entity_id": ["lawn_mower.mower_1", "group.empty"]}, [1]),
        ({"entity_id": "lawn_mower.mower_1", "exclude": {"entity_id": ["group.unknown"]}}, [1]),
        ({"device_id": "device_2"}, [2]),
        ({"device_id": ["device_1"]}, [1]),
        ({"device_id": ["device_1"], "entity_id": "lawn_mower.mower_2"}, [1, 2]),
        ({"device_id": "device_1", "area_id": "kitchen", "floor_id": "inside", "label_id": "mowers"}, [1]),
        ({"device_id": "device_1", "exclude": {"area_id": ["unknown"]}}, [1]),
        ({"device_id": ["device_1", "device_2"], "exclude": {"entity_id": ["lawn_mower.mower_1"]}}, [2]),
    ],
)
def test_target_reaches_only_the_named_mowers(target: dict[str, Any], numbers: list[int]) -> None:
    assert started(target) == numbers


@pytest.mark.parametrize(
    "target",
    [
        {"serial_number": "MGC-TEST-9999"},
        {"serial_number": [SERIAL, "MGC-TEST-9999"]},
        {"serial_number": ""},  # e.g. an empty template
        {"serial_number": []},
        {"entity_id": "lawn_mower.unknown"},
        {"entity_id": ["lawn_mower.mower_1", "lawn_mower.unknown"]},
        {"entity_id": "light.lamp"},
        {"entity_id": "group.mixed"},
        {"entity_id": "group.empty"},
        {"entity_id": "group.unknown"},
        {"entity_id": ["lawn_mower.mower_1", "group.unknown"]},
        {"entity_id": "group.with_missing_group"},
        {"entity_id": []},
        {"device_id": "unknown"},
        {"device_id": ["device_1", "unknown"]},
        {"device_id": "device_lamp"},
        {"device_id": "none"},
        {"device_id": None},
        {"area_id": "garden"},  # no mower there
        {"area_id": "unknown"},
        {"floor_id": "outside"},
        {"label_id": "mowers"},
        {"device_id": "device_1", "area_id": "unknown"},
        {"device_id": "device_1", "floor_id": ["outside", "unknown"]},
        {"device_id": "device_1", "label_id": "unknown"},
        {"device_id": "device_1", "exclude": {"device_id": "device_1"}},
        {"exclude": {"device_id": "device_1"}},
    ],
    ids=str,
)
def test_target_without_a_mower_is_an_error_and_starts_nothing(target: dict[str, Any]) -> None:
    with pytest.raises(ServiceValidationError, match="No target mower found"):
        started(target)


def test_error_names_the_item_that_is_no_mower() -> None:
    with pytest.raises(ServiceValidationError, match=r"for entity_id 'light\.lamp', device_id 'unknown'\. No command"):
        started({"entity_id": ["lawn_mower.mower_1", "light.lamp"], "device_id": "unknown"})


@pytest.mark.parametrize(
    ("target", "numbers"),
    [
        ({"area_id": "garden"}, [1]),
        ({"area_id": ["kitchen", "yard"]}, [2]),
        ({"area_id": "garden", "device_id": "device_2"}, [1, 2]),
        ({"floor_id": "outside"}, [1, 2]),
        ({"floor_id": "outside", "exclude": {"area_id": ["garden"], "entity_id": ["light.lamp"]}}, [2]),
    ],
)
def test_areas_and_floors(target: dict[str, Any], numbers: list[int]) -> None:
    def place(registries: FakeRegistries) -> None:
        registries.devices["device_1"].area_id = "garden"
        registries.devices["device_2"].area_id = "garden"
        registries.entities["lawn_mower.mower_2"].area_id = "yard"  # wins over the area of the device

    assert started(target, place) == numbers


@pytest.mark.parametrize("labelled", ["entity", "device", "area"])
def test_labels(labelled: str) -> None:
    def label(registries: FakeRegistries) -> None:
        registries.devices["device_1"].area_id = "yard"
        registries.devices["device_2"].area_id = "garden"
        {
            "entity": registries.entities["lawn_mower.mower_2"],
            "device": registries.devices["device_2"],
            "area": registries.areas["garden"],
        }[labelled].labels.add("mowers")

    assert started({"label_id": "mowers"}, label) == [2]


def test_label_on_another_entity_of_the_mower_does_not_start_it() -> None:
    # e.g. a label for all battery sensors
    with pytest.raises(ServiceValidationError):
        started(
            {"label_id": "batteries"},
            lambda registries: registries.entities["sensor.mower_1_battery"].labels.add("batteries"),
        )


def test_hidden_mower_is_only_reached_by_its_id_but_can_be_excluded_by_area() -> None:
    def hide(registries: FakeRegistries) -> None:
        registries.devices["device_1"].area_id = registries.devices["device_2"].area_id = "garden"
        registries.entities["lawn_mower.mower_1"].hidden_by = "user"

    assert started({"area_id": "garden"}, hide) == [2]
    assert started({"entity_id": "lawn_mower.mower_1"}, hide) == [1]
    with pytest.raises(ServiceValidationError):
        started({"entity_id": "lawn_mower.mower_1", "exclude": {"area_id": "garden"}}, hide)


def test_mower_of_an_account_that_is_not_loaded_is_an_error() -> None:
    def add(registries: FakeRegistries) -> None:
        registries.devices["device_3"] = SimpleNamespace(
            identifiers={(DOMAIN, "MGC-TEST-0003")}, area_id=None, labels=set()
        )

    with pytest.raises(ServiceValidationError, match="device_3"):
        started({"device_id": "device_3"}, add)


@pytest.mark.parametrize(
    ("service", "data"),
    [
        ("start_full_mow", {}),
        ("stop_mow", {}),
        ("return_to_dock", {}),
        ("set_mow_height", {"mow_height": 50}),
        ("set_voice_volume", {"voice_volume": 30}),
        ("set_custom_mowing_direction", {"mow_direction": 90}),
        ("set_mowing_schedule", {"entries": []}),
        ("start_zone_mow", {"zones": 100}),
        ("start_auto_zone_mow", {"auto_zones": 1}),
    ],
)
def test_every_service_respects_the_target(service: str, data: dict[str, Any]) -> None:
    first, second = FakeMower(ZONES), FakeMower(ZONES, serial_number=OTHER_SERIAL)
    services = Services(first, second)
    with pytest.raises(ServiceValidationError):
        services.call(service, device_id=["unknown"], **data)
    assert first.commands == second.commands == []
    if service not in ("stop_mow", "return_to_dock"):
        with pytest.raises(ServiceValidationError, match="No command was sent"):
            services.call(service, device_id=["device_2", "unknown"], **data)
        assert first.commands == second.commands == []
    services.call(service, device_id=["device_2"], **data)
    assert first.commands == []
    assert second.commands[-1] == STATUS_REQUEST


# -- stopping and docking: a problem with one mower must not keep the others running ---------------------

HALT_SERVICES = pytest.mark.parametrize(
    ("service", "command"), [("stop_mow", ("stop_all_tasks", 1)), ("return_to_dock", ("charge_start", 1))]
)


def fail_command(monkeypatch: pytest.MonkeyPatch, mower: FakeMower, failing: str) -> None:
    """Let the cloud refuse one command of this mower."""
    send = mower.client.async_publish_service_command

    async def publish(*, cmd: str, data: Any) -> None:
        if cmd == failing:
            raise HandwiseGenieApiError(f"Command '{cmd}' failed (500)")
        await send(cmd=cmd, data=data)

    monkeypatch.setattr(mower.client, "async_publish_service_command", publish)


@HALT_SERVICES
@pytest.mark.parametrize(
    "target",
    [
        {"entity_id": ["lawn_mower.unknown", "lawn_mower.mower_2"]},
        {"device_id": ["device_2", "unknown"]},
        {"serial_number": ["unknown", OTHER_SERIAL]},
        {"device_id": "device_2", "area_id": "unknown"},
        {"device_id": "device_2", "floor_id": "unknown"},
        {"device_id": "device_2", "label_id": "unknown"},
        {"entity_id": "group.mixed"},
        {"entity_id": ["group.unknown", "lawn_mower.mower_2"]},
        {"entity_id": "group.with_missing_group"},
    ],
    ids=str,
)
def test_halt_reaches_the_known_mowers_of_a_mixed_target(
    service: str, command: tuple[str, Any], target: dict[str, Any]
) -> None:
    first, second = FakeMower(), FakeMower(serial_number=OTHER_SERIAL)
    services = Services(
        first,
        second,
        groups={
            "group.mixed": ["lawn_mower.unknown", "lawn_mower.mower_2"],
            "group.with_missing_group": ["group.unknown", "lawn_mower.mower_2"],
        },
    )
    with pytest.raises(
        ServiceValidationError, match=rf"found for \w+ '[\w.]*unknown'\. The command was sent to: {OTHER_SERIAL}\.$"
    ):
        services.call(service, **target)
    assert first.commands == []
    assert second.commands == [command, STATUS_REQUEST]
    assert second.refreshes == 1


@HALT_SERVICES
def test_halt_goes_on_after_a_cloud_error(
    monkeypatch: pytest.MonkeyPatch, service: str, command: tuple[str, Any]
) -> None:
    first, second = FakeMower(), FakeMower(serial_number=OTHER_SERIAL)
    fail_command(monkeypatch, first, command[0])
    with pytest.raises(HandwiseGenieApiError) as caught:
        Services(first, second).call(service, device_id=["device_1", "device_2", "unknown"])
    assert str(caught.value) == (
        f"No target mower found for device_id 'unknown'. Mower {SERIAL}: Command '{command[0]}' failed (500). "
        f"The command was sent to: {OTHER_SERIAL}."
    )
    assert first.commands == []
    assert second.commands == [command, STATUS_REQUEST]


@HALT_SERVICES
def test_halt_goes_on_after_a_failed_status_request(
    monkeypatch: pytest.MonkeyPatch, service: str, command: tuple[str, Any]
) -> None:
    first, second = FakeMower(), FakeMower(serial_number=OTHER_SERIAL)
    fail_command(monkeypatch, first, "get_all_props")
    with pytest.raises(HandwiseGenieApiError, match=f"'get_all_props' failed.*sent to: {SERIAL}, {OTHER_SERIAL}"):
        Services(first, second).call(service)
    assert first.commands == [command]
    assert second.commands == [command, STATUS_REQUEST]


@HALT_SERVICES
def test_halt_does_not_claim_success_when_no_mower_was_reached(
    monkeypatch: pytest.MonkeyPatch, service: str, command: tuple[str, Any]
) -> None:
    mower = FakeMower()
    fail_command(monkeypatch, mower, command[0])
    with pytest.raises(HandwiseGenieApiError) as caught:
        Services(mower).call(service)
    assert "was sent" not in str(caught.value)


@pytest.mark.parametrize("service", ["stop_mow", "return_to_dock"])
@pytest.mark.parametrize(
    "target",
    [
        {"entity_id": ["lawn_mower.unknown"]},
        {"area_id": "garden"},
        {"entity_id": []},
        {"device_id": ["device_1", "unknown"], "exclude": {"device_id": ["device_1"]}},
    ],
    ids=str,
)
def test_halt_without_any_known_mower_sends_nothing(service: str, target: dict[str, Any]) -> None:
    mower = FakeMower()
    with pytest.raises(ServiceValidationError, match="No command was sent"):
        Services(mower).call(service, **target)
    assert mower.commands == []


# -- services.yaml: what the Home Assistant UI offers and sends ----------------------------------------


def service_fields(service: str) -> dict[str, Any]:
    """Return the fields of a service as described for the UI."""
    return yaml.safe_load((Path(mgc_mower.__file__).parent / "services.yaml").read_text())[service]["fields"]


def test_every_offered_mow_height_is_accepted() -> None:
    mower = FakeMower()
    services = Services(mower)
    for option in service_fields("set_mow_height")["mow_height"]["selector"]["select"]["options"]:
        services.call("set_mow_height", mow_height=option)
        assert mower.commands[-2] == ("param_set", {"cutter_height": int(option), "rid_switch": 0})


def test_mow_height_is_the_only_dropdown() -> None:
    """A new dropdown needs a test like the one above, because the UI sends its options as text."""
    services = yaml.safe_load((Path(mgc_mower.__file__).parent / "services.yaml").read_text())
    dropdowns = [
        (service, name)
        for service, description in services.items()
        for name, values in description["fields"].items()
        if "select" in values["selector"]
    ]
    assert dropdowns == [("set_mow_height", "mow_height")]


@pytest.mark.parametrize("height", [50, 50.0, "50"])
def test_mow_height_is_sent_as_a_whole_number(height: Any) -> None:
    mower = FakeMower()
    Services(mower).call("set_mow_height", mow_height=height)
    assert mower.commands[0] == ("param_set", {"cutter_height": 50, "rid_switch": 0})
    assert type(mower.commands[0][1]["cutter_height"]) is int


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
