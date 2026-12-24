"""Tests of the zone lists read from the area file and the shadow."""

from __future__ import annotations

from typing import Any

import pytest

from custom_components.mgc_mower import zones

FRONT = {"id": 1, "name": "Front"}
BACK = {"id": 2, "name": "Back"}


@pytest.mark.parametrize(
    ("read", "keys", "shadow_key"),
    [
        (zones.manual_zones, ["custom_areas", "zones", "customAreas"], "custom_areas"),
        (
            zones.auto_zones,
            ["region_areas", "regionAreas", "auto_regions", "autoRegions", "auto_zones", "autoZones", "regions"],
            "region_areas",
        ),
    ],
)
def test_zones_come_from_the_area_file_before_the_shadow(read: Any, keys: list[str], shadow_key: str) -> None:
    for key in keys:
        assert read({"_area_definition": {key: [FRONT]}, shadow_key: [BACK]}) == [FRONT], key
        # An empty list in the file is no answer, the shadow is asked next.
        assert read({"_area_definition": {key: []}, shadow_key: [BACK]}) == [BACK], key


def test_manual_and_auto_zones_are_not_mixed_up() -> None:
    # The two kinds are started with different commands and have separate ids.
    data = {"_area_definition": {"custom_areas": [FRONT], "region_areas": [BACK]}}
    assert zones.manual_zones(data) == [FRONT]
    assert zones.auto_zones(data) == [BACK]


@pytest.mark.parametrize("area", [None, "text", [], {}, {"custom_areas": "text", "region_areas": {"id": 1}}])
def test_unusable_area_data_gives_no_zones(area: Any) -> None:
    assert zones.manual_zones({"_area_definition": area}) == []
    assert zones.auto_zones({"_area_definition": area}) == []


def test_damaged_zones_are_skipped() -> None:
    assert zones.manual_zones({"custom_areas": [None, FRONT, 7, "Back"]}) == [FRONT]


@pytest.mark.parametrize(
    ("active_area", "ids"),
    [({"id": [3, 1]}, [3, 1]), ({"id": [3, None, "1"]}, [3]), ({"id": 3}, []), ({}, []), (None, [])],
)
def test_active_manual_zone_ids(active_area: Any, ids: list[int]) -> None:
    assert zones.active_manual_zone_ids({"active_area": active_area}) == ids


def test_attribute_payload_keeps_zero_and_drops_missing_and_unknown_fields() -> None:
    zone = {"id": 0, "name": "", "mow_head": 0, "x": 0, "y": None, "internal": "secret"}
    assert zones.zone_attribute_payload([zone]) == [{"id": 0, "name": "", "mow_head": 0, "x": 0}]
