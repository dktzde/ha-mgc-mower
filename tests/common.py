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
