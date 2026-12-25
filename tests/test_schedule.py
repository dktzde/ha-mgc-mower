"""Tests of the weekly schedule: what is sent to the mower and how its report is read."""

from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from typing import Any

import pytest

from custom_components.mgc_mower import schedule


@pytest.fixture(autouse=True)
def summer_time(monkeypatch: pytest.MonkeyPatch) -> None:
    """Local time is UTC+2 unless a test sets something else."""
    set_utc_offset(monkeypatch, timedelta(hours=2))


def set_utc_offset(monkeypatch: pytest.MonkeyPatch, offset: timedelta) -> None:
    monkeypatch.setattr(schedule.dt_util, "now", lambda: datetime(2026, 7, 1, 12, 0, tzinfo=timezone(offset)))


def entry(**changes: Any) -> dict[str, Any]:
    """A valid schedule entry; None as value removes the key."""
    values = {
        "weekday": "mon",
        "start": time(17, 0),
        "end": time(19, 0),
        "cutter_height": 55,
        "direction": "perpendicular",
    } | changes
    return {key: value for key, value in values.items() if value is not None}


def build_one(**changes: Any) -> dict[str, Any]:
    """Build the command for one entry and return this entry as sent to the mower."""
    (value,) = schedule.build_schedule_command([entry(**changes)])["value"]
    return value


# -- writing ------------------------------------------------------------------------------------------


def test_command_equals_the_one_captured_from_the_app() -> None:
    assert schedule.build_schedule_command([entry()]) == {
        "value": [
            {
                "start_time": 61200,
                "end_time": 68400,
                "repeat": 1,
                "cutter_height": 55,
                "cutter_direction": 1,
                "week": 1,
                "active": 1,
                "unlock": 1,
                "workmode": 0,
            }
        ],
        "timezone": 2,
        "timezone_sec": 7200,
    }


@pytest.mark.parametrize(
    ("weekday", "week"),
    [("mon", 1), ("tue", 2), ("wed", 3), ("thu", 4), ("fri", 5), ("sat", 6), ("sun", 7)],
)
def test_weekday_numbers(weekday: str, week: int) -> None:
    assert build_one(weekday=weekday)["week"] == week


@pytest.mark.parametrize(("direction", "number"), [("perpendicular", 1), ("parallel", 2), ("cross", 3), (None, 1)])
def test_direction_numbers(direction: str | None, number: int) -> None:
    assert build_one(direction=direction)["cutter_direction"] == number


def test_several_weekdays_become_one_entry_each_in_weekly_order() -> None:
    value = schedule.build_schedule_command(
        [
            entry(weekday="sun"),
            entry(weekday=None, weekdays=["fri", "mon"], start=time(15, 30)),
            entry(weekday="mon", start=time(8, 0), end=time(9, 0)),
        ]
    )["value"]
    assert [(item["week"], item["start_time"]) for item in value] == [
        (1, 8 * 3600),
        (1, 15 * 3600 + 1800),
        (5, 15 * 3600 + 1800),
        (7, 17 * 3600),
    ]


def test_no_end_means_until_finished() -> None:
    assert build_one(end=None)["end_time"] == -1
    assert schedule.build_schedule_command([entry() | {"end": None}])["value"][0]["end_time"] == -1


def test_empty_list_clears_the_schedule() -> None:
    assert schedule.build_schedule_command([])["value"] == []


@pytest.mark.parametrize("end", [time(17, 0), time(16, 59), time(0, 0)])
def test_end_must_be_after_the_start(end: time) -> None:
    # Midnight is 0 seconds, not 24:00, and must not become "until finished" either.
    with pytest.raises(ValueError, match="after its start"):
        schedule.build_schedule_command([entry(end=end)])


@pytest.mark.parametrize("height", [30, 35, 50, 70])
def test_cutting_height_is_sent_in_mm(height: int) -> None:
    assert build_one(cutter_height=height)["cutter_height"] == height


@pytest.mark.parametrize("height", [-30, 0, 5, 25, 29, 52, 71, 75, 550])
def test_cutting_height_outside_the_limits_is_refused(height: int) -> None:
    with pytest.raises(ValueError, match="Cutting height must be 30-70 mm in steps of 5 mm"):
        schedule.build_schedule_command([entry(cutter_height=height)])


@pytest.mark.parametrize("days", [{"weekday": None}, {"weekday": None, "weekdays": []}, {"weekday": "monday"}])
def test_missing_or_unknown_weekday_is_refused(days: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        schedule.build_schedule_command([entry(**days)])


def test_one_invalid_entry_refuses_the_whole_schedule() -> None:
    # The command replaces the plan in the mower, so a partial plan would silently drop days.
    with pytest.raises(ValueError):
        schedule.build_schedule_command([entry(), entry(weekday="tue", cutter_height=33)])


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"start": None}, "needs start"),
        ({"cutter_height": None}, "needs cutter_height"),
        ({"direction": "diagonal"}, "one of perpendicular, parallel, cross"),
    ],
)
def test_incomplete_entry_is_reported_as_value_error(changes: dict[str, Any], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        schedule.build_schedule_command([entry(**changes)])


@pytest.mark.parametrize("key", ["start", "cutter_height", "direction"])
def test_field_without_a_value_is_reported_as_value_error(key: str) -> None:
    # As read back from the sensor when the mower reports something unreadable.
    with pytest.raises(ValueError):
        schedule.build_schedule_command([entry() | {key: None}])


@pytest.mark.parametrize(
    ("offset", "hours", "seconds"),
    [
        (timedelta(hours=1), 1, 3600),
        (timedelta(0), 0, 0),
        (timedelta(hours=5, minutes=30), 5.5, 19800),
        (timedelta(hours=-3, minutes=-30), -3.5, -12600),
        (timedelta(hours=-8), -8, -28800),
    ],
)
def test_local_time_zone_is_sent(
    monkeypatch: pytest.MonkeyPatch, offset: timedelta, hours: float, seconds: int
) -> None:
    set_utc_offset(monkeypatch, offset)
    command = schedule.build_schedule_command([entry()])
    assert (command["timezone"], command["timezone_sec"]) == (hours, seconds)
    assert command["value"][0]["start_time"] == 61200  # start times stay local


# -- reading ------------------------------------------------------------------------------------------


def report(*entries: Any) -> dict[str, Any]:
    """Reported state with these schedule entries."""
    return {"appointment": {"value": list(entries), "timezone": 2, "timezone_sec": 7200}}


@pytest.mark.parametrize(
    "state", [{}, {"appointment": None}, {"appointment": []}, {"appointment": {}}, {"appointment": {"value": None}}]
)
def test_no_reported_schedule_is_none(state: dict[str, Any]) -> None:
    assert schedule.schedule_entries(state) is None


def test_empty_reported_schedule_is_an_empty_list() -> None:
    # Different from "not reported": the mower has a schedule without entries.
    assert schedule.schedule_entries(report()) == []


def test_reported_entries_are_readable() -> None:
    state = report(
        {"week": 1, "start_time": 61200, "end_time": 68400, "cutter_height": 55, "cutter_direction": 3},
        {"week": 7, "start_time": 0, "end_time": -1, "cutter_height": 30, "cutter_direction": 2},
    )
    entries = schedule.schedule_entries(state)
    assert entries == [
        {"weekday": "mon", "start": "17:00", "end": "19:00", "cutter_height": 55, "direction": "cross"},
        {"weekday": "sun", "start": "00:00", "end": None, "cutter_height": 30, "direction": "parallel"},
    ]
    assert schedule.schedule_summary(entries) == "mon 17:00-19:00 55 mm cross, sun 00:00-finished 30 mm parallel"


@pytest.mark.parametrize("week", [0, 8, -1, None, "1"])
def test_unknown_reported_weekday_is_never_shown_as_a_wrong_day(week: Any) -> None:
    (result,) = schedule.schedule_entries(report({"week": week}))
    assert result["weekday"] == week


@pytest.mark.parametrize("seconds", [-2, 86400, None, "61200", True, 61200.0])
def test_unusable_reported_time_is_none(seconds: Any) -> None:
    (result,) = schedule.schedule_entries(report({"week": 1, "start_time": seconds}))
    assert result["start"] is None


def test_damaged_report_does_not_hide_the_valid_entries() -> None:
    valid = {"week": 2, "start_time": 3600, "end_time": 7200, "cutter_height": 40, "cutter_direction": 9}
    entries = schedule.schedule_entries(report("text", None, {}, valid))
    assert entries[0] == {"weekday": None, "start": None, "end": None, "cutter_height": None, "direction": None}
    assert entries[1:] == [
        {"weekday": "tue", "start": "01:00", "end": "02:00", "cutter_height": 40, "direction": 9}
    ]


# -- round trip ---------------------------------------------------------------------------------------


def test_schedule_survives_writing_reading_and_writing_again() -> None:
    first = schedule.build_schedule_command(
        [
            entry(weekday=None, weekdays=list(schedule.WEEKDAYS), start=time(6, 5), end=time(23, 59)),
            entry(weekday="wed", start=time(0, 0), end=None, cutter_height=70, direction="cross"),
            entry(weekday="sat", start=time(12, 30), end=time(12, 31), cutter_height=30, direction="parallel"),
        ]
    )
    entries = schedule.schedule_entries({"appointment": first})
    assert len(entries) == 9
    second = schedule.build_schedule_command(
        [
            item
            | {
                "start": time.fromisoformat(item["start"]),
                "end": time.fromisoformat(item["end"]) if item["end"] else None,
            }
            for item in entries
        ]
    )
    assert second == first
