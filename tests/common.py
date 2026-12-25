"""Fake mower for the tests. All serial numbers, names and values are made up."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

SERIAL = "MGC-TEST-0001"
OTHER_SERIAL = "MGC-TEST-0002"


class FakeClient:
    """Records the commands instead of sending them to a mower."""

    def __init__(self, serial_number: str) -> None:
        self.serial_number = serial_number
        self.commands: list[tuple[str, Any]] = []

    async def async_publish_service_command(self, *, cmd: str, data: Any) -> None:
        self.commands.append((cmd, data))

    async def async_request_all_properties(self) -> None:
        await self.async_publish_service_command(cmd="get_all_props", data=1)


class FakeMower:
    """Same attributes as the coordinator of one mower, with a fixed reported state."""

    def __init__(self, state: dict[str, Any] | None = None, *, serial_number: str = SERIAL) -> None:
        self.client = FakeClient(serial_number)
        self.device = SimpleNamespace(serial_number=serial_number, alias="Test mower", model="MGC1000")
        self.reported_state = state or {}
        self.last_update_success = True
        self.refreshes = 0

    @property
    def commands(self) -> list[tuple[str, Any]]:
        """Commands sent so far, in order."""
        return self.client.commands

    async def async_request_refresh(self) -> None:
        self.refreshes += 1


class FakeRegistries:
    """Area, device and entity registry of Home Assistant.

    Mower n is the device "device_n" with the entities lawn_mower.mower_n and sensor.mower_n_battery, no matter
    whether they are available. The lamp belongs to another integration. The tests change entries directly.
    """

    def __init__(self, *mowers: FakeMower) -> None:
        self.areas = {
            name: SimpleNamespace(floor_id=floor, labels=set())
            for name, floor in {"garden": "outside", "yard": "outside", "kitchen": "inside"}.items()
        }
        self.floors = {"outside": SimpleNamespace(), "inside": SimpleNamespace()}
        self.labels = {"mowers": SimpleNamespace(), "batteries": SimpleNamespace()}
        self.devices = {"device_lamp": self._device(("lamp", "1"))}
        self.entities = {"light.lamp": self._entity("lamp", "device_lamp", "1")}
        for number, mower in enumerate(mowers, start=1):
            serial_number, device_id = mower.client.serial_number, f"device_{number}"
            self.devices[device_id] = self._device(("mgc_mower", serial_number))
            for entity_id, key in (
                (f"lawn_mower.mower_{number}", "lawn_mower"),
                (f"sensor.mower_{number}_battery", "battery_level"),
            ):
                self.entities[entity_id] = self._entity("mgc_mower", device_id, f"{serial_number}_{key}")

    @staticmethod
    def _device(identifier: tuple[str, str]) -> SimpleNamespace:
        return SimpleNamespace(identifiers={identifier}, area_id=None, labels=set())

    @staticmethod
    def _entity(platform: str, device_id: str, unique_id: str) -> SimpleNamespace:
        return SimpleNamespace(
            platform=platform, device_id=device_id, unique_id=unique_id, area_id=None, labels=set(), hidden_by=None
        )

    def _entity_id(self, domain: str, platform: str, unique_id: str) -> str | None:
        for entity_id, entity in self.entities.items():
            if (entity_id.split(".")[0], entity.platform, entity.unique_id) == (domain, platform, unique_id):
                return entity_id
        return None

    def as_hass_attributes(self) -> dict[str, Any]:
        """Return the attributes from which tests/ha_stubs.py takes the registries."""
        return {
            "area_registry": SimpleNamespace(async_get_area=self.areas.get),
            "floor_registry": SimpleNamespace(async_get_floor=self.floors.get),
            "label_registry": SimpleNamespace(async_get_label=self.labels.get),
            "device_registry": SimpleNamespace(async_get=self.devices.get),
            "entity_registry": SimpleNamespace(async_get=self.entities.get, async_get_entity_id=self._entity_id),
        }
