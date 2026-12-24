"""Tests of the mowing parameter helpers."""

from __future__ import annotations

from typing import Any

import pytest

from custom_components.mgc_mower import mow_params


@pytest.mark.parametrize("value", [True, 1, "1", "true", " ON ", "Enabled", "enable"])
def test_enabled_values(value: Any) -> None:
    assert mow_params.coerce_enabled_value(value) is True


@pytest.mark.parametrize("value", [False, 0, 2, -1, "0", "off", "", None, {"value": 1}, [1]])
def test_everything_else_is_disabled(value: Any) -> None:
    assert mow_params.coerce_enabled_value(value) is False


@pytest.mark.parametrize(
    ("value", "number"),
    [
        (5, 5),
        (True, 1),
        (5.9, 5),
        (" 42 ", 42),
        ("-3", -3),
        ({"value": "7"}, 7),
        ({"value": {"value": 7}}, 7),
        ({}, None),
        ("", None),
        ("-", None),
        ("4.5", None),
        ("on", None),
        (None, None),
        ([5], None),
    ],
)
def test_raw_int_value(value: Any, number: int | None) -> None:
    assert mow_params.raw_int_value(value) == number


@pytest.mark.xfail(
    raises=ValueError, strict=True, reason='raw_int_value checks lstrip("-"), so "--5" passes the check and int() fails'
)
def test_raw_int_value_ignores_malformed_numbers() -> None:
    assert mow_params.raw_int_value("--5") is None


@pytest.mark.parametrize(
    ("data", "enabled"),
    [
        ({"param_set": {"enable_adaptive_head": 0}}, True),
        ({"param_set": {"enable_adaptive_head": 1}}, False),
        ({"param_set": None}, False),
        ({}, False),
    ],
)
def test_custom_direction_is_the_opposite_of_the_adaptive_direction(data: dict[str, Any], enabled: bool) -> None:
    assert mow_params.custom_direction_enabled_from_state(data) is enabled


def test_visual_inspection_levels_match_in_both_directions() -> None:
    levels = [mow_params.nest_visual_inspection_level_from_option(o) for o in ("Low", "Medium", "High")]
    assert levels == [0, 1, 2]
    for option in mow_params.NEST_VISUAL_INSPECTION_OPTIONS:
        level = mow_params.nest_visual_inspection_level_from_option(option)
        assert mow_params.nest_visual_inspection_option_from_state({"nest_pobctl_level": level}) == option
    assert mow_params.nest_visual_inspection_option_from_state({"nest_pobctl_level": 3}) is None
    assert mow_params.nest_visual_inspection_option_from_state({}) is None


def test_changing_one_nest_value_keeps_the_others() -> None:
    state = {
        "nest_switch": 0,
        "nest_mow_count": 3,
        "nest_cutter_height": "45",
        "nest_pobctl_switch": 1,
        "nest_pobctl_level": 0,
        "param_set": {"cutter_height": 60},
    }
    assert mow_params.build_nest_mow_params_payload(state, nest_switch=True) == {
        "nest_switch": 1,
        "nest_mow_count": 3,
        "nest_cutter_height": 45,
        "nest_pobctl_switch": 1,
        "nest_pobctl_level": 0,
    }


@pytest.mark.parametrize(("param_set", "height"), [({"cutter_height": 60}, 60), ({}, 35), (None, 35)])
def test_nest_defaults_when_the_mower_reports_nothing(param_set: Any, height: int) -> None:
    assert mow_params.build_nest_mow_params_payload({"param_set": param_set}) == {
        "nest_switch": 0,
        "nest_mow_count": 1,
        "nest_cutter_height": height,
        "nest_pobctl_switch": 0,
        "nest_pobctl_level": 1,
    }
