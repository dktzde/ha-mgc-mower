"""Tests of the notification about unknown event codes: once per code and installation, without private data."""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any
from urllib.parse import unquote_plus

import pytest

from custom_components.mgc_mower import event_notice
from custom_components.mgc_mower.const import CONF_NOTIFY_UNKNOWN_EVENT_CODES

from .common import OTHER_SERIAL, SERIAL, FakeMower


class Installation:
    """One Home Assistant installation: its storage file survives a restart, its memory does not."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.storage: dict[str, Any] = {}
        self.options: dict[str, Any] = {}
        self.notifications: list[SimpleNamespace] = []
        monkeypatch.setattr(
            event_notice.persistent_notification,
            "async_create",
            lambda hass, message, **kwargs: self.notifications.append(SimpleNamespace(message=message, **kwargs)),
        )
        self.restart()

    def restart(self) -> None:
        self.hass = SimpleNamespace(
            data={}, storage=self.storage, config=SimpleNamespace(language="en"), async_create_task=self._create_task
        )

    @staticmethod
    def _create_task(coro: Coroutine[Any, Any, None]) -> asyncio.Task[None]:
        return asyncio.get_running_loop().create_task(coro)

    def watch(self, mower: FakeMower) -> event_notice.UnknownEventCodeWatcher:
        notified = asyncio.run(event_notice.async_get_notified_event_codes(self.hass))
        return event_notice.UnknownEventCodeWatcher(
            self.hass, SimpleNamespace(options=self.options), mower, notified, "0.3.0"
        )

    @property
    def codes(self) -> list[int]:
        """Codes the user was told about, in order."""
        return [int(item.notification_id.rpartition("_")[2]) for item in self.notifications]


@pytest.fixture
def installation(monkeypatch: pytest.MonkeyPatch) -> Installation:
    return Installation(monkeypatch)


def report(watcher: event_notice.UnknownEventCodeWatcher, mower: FakeMower, *codes: Any) -> None:
    """Let the mower report these codes one after the other."""
    for code in codes:
        mower.reported_state = mower.reported_state | {"event_code": code}
        watcher.async_check()


def test_each_unknown_code_is_reported_once(installation: Installation) -> None:
    mower = FakeMower()
    report(installation.watch(mower), mower, 9001, 9001, 0, "9001", 9002, 9001)
    assert installation.codes == [9001, 9002]


def test_reported_codes_are_remembered_after_a_restart(installation: Installation) -> None:
    mower = FakeMower()
    report(installation.watch(mower), mower, 9002, 9001)
    installation.restart()
    report(installation.watch(mower), mower, 9001, 9002, 9003)
    assert installation.codes == [9002, 9001, 9003]
    assert installation.storage == {"mgc_mower.unknown_event_codes": {"codes": [9001, 9002, 9003]}}


def test_two_mowers_share_the_reported_codes(installation: Installation) -> None:
    first, second = FakeMower(), FakeMower(serial_number=OTHER_SERIAL)
    first_watcher, second_watcher = installation.watch(first), installation.watch(second)
    report(first_watcher, first, 9001)
    report(second_watcher, second, 9001)
    assert installation.codes == [9001]


def test_no_event_and_known_codes_are_silent(installation: Installation) -> None:
    mower = FakeMower()
    watcher = installation.watch(mower)
    watcher.async_check()  # no event_code at all
    report(watcher, mower, 0, "0", "", None, 23, "18", True)
    assert installation.codes == []
    assert installation.storage == {}


def test_old_data_after_a_failed_update_is_ignored(installation: Installation) -> None:
    mower = FakeMower()
    watcher = installation.watch(mower)
    mower.last_update_success = False
    report(watcher, mower, 9001)
    assert installation.codes == []


def test_option_turns_the_notification_off(installation: Installation) -> None:
    mower = FakeMower()
    watcher = installation.watch(mower)
    installation.options[CONF_NOTIFY_UNKNOWN_EVENT_CODES] = False
    report(watcher, mower, 9001)
    assert installation.codes == []
    # Not told means not remembered: the code is reported when the option is on again.
    installation.options[CONF_NOTIFY_UNKNOWN_EVENT_CODES] = True
    report(watcher, mower, 9001)
    assert installation.codes == [9001]


def test_link_shows_what_happened_when_the_code_appeared(
    installation: Installation, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = datetime(2026, 7, 1, 18, 3, tzinfo=timezone(timedelta(hours=2)))
    monkeypatch.setattr(event_notice.dt_util, "now", lambda: clock)
    installation.options[CONF_NOTIFY_UNKNOWN_EVENT_CODES] = False
    mower = FakeMower({"mode": "globalmowing"})
    watcher = installation.watch(mower)
    report(watcher, mower, 66, 9001)

    # Half an hour later the mower does something else, but still reports the same code.
    clock += timedelta(minutes=30)
    mower.reported_state = mower.reported_state | {"mode": "charge"}
    installation.options[CONF_NOTIFY_UNKNOWN_EVENT_CODES] = True
    watcher.async_check()
    (notification,) = installation.notifications
    message = unquote_plus(notification.message)
    for field in ("previous_code=66&", "mode=globalmowing&", "seen_at=2026-07-01 18:03 (UTC+02:00)&"):
        assert field in message


def test_nothing_private_goes_into_the_link_or_the_log(
    installation: Installation, caplog: pytest.LogCaptureFixture
) -> None:
    private = {
        "sn": SERIAL,
        "sta_ip_addr": "192.0.2.10",
        "ssid": "Test-Wifi",
        "latitude": 12.3456,
        "username": "user@example.com",
    }
    mower = FakeMower(private | {"mode": "charge", "fw_version": {"ui_board": "0.3.5"}})
    mower.device.alias = "Garden of Jane Doe"
    report(installation.watch(mower), mower, 9001)

    (notification,) = installation.notifications
    link = notification.message.partition("](")[2].partition(")")[0]
    assert link.startswith("https://github.com/dktzde/ha-mgc-mower/issues/new?")
    assert "event_code=9001&" in link
    assert link in caplog.text  # the warning in the log shows the same link
    for text in (unquote_plus(link), unquote_plus(caplog.text)):
        for value in (*private.values(), mower.device.alias):
            assert str(value) not in text


def test_damaged_storage_entries_are_ignored(installation: Installation) -> None:
    installation.storage[event_notice.STORAGE_KEY] = {"codes": [9001, "9002", None, "text"]}
    mower = FakeMower()
    report(installation.watch(mower), mower, 9001, 9002, 9003)
    assert installation.codes == [9003]


def test_failed_storage_access_is_tried_again(installation: Installation) -> None:
    installation.storage[event_notice.STORAGE_KEY] = OSError("disk error")
    with pytest.raises(OSError):
        installation.watch(FakeMower())
    installation.storage[event_notice.STORAGE_KEY] = {"codes": [9001]}
    mower = FakeMower()
    report(installation.watch(mower), mower, 9001)
    assert installation.codes == []
