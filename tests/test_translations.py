"""Tests of the translations and the version number."""

from __future__ import annotations

from collections.abc import Iterator
import importlib
import json
from pathlib import Path
import re
from typing import Any

import pytest

from custom_components import mgc_mower

COMPONENT = Path(mgc_mower.__file__).parent
LANGUAGES = ("en", "de", "fr")


def load(name: str) -> dict[str, Any]:
    """Read a JSON file; a key that is there twice is an error, not silently the last one."""

    def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        keys = [key for key, _ in pairs]
        assert len(keys) == len(set(keys)), f"duplicate key in {name}: {keys}"
        return dict(pairs)

    return json.loads((COMPONENT / name).read_text(encoding="utf-8"), object_pairs_hook=unique)


def flatten(tree: dict[str, Any], prefix: str = "") -> Iterator[tuple[str, str]]:
    """Yield ("entity.sensor.mode.name", "Mode") for every text."""
    for key, value in tree.items():
        if isinstance(value, dict):
            yield from flatten(value, f"{prefix}{key}.")
        else:
            yield f"{prefix}{key}", value


STRINGS = dict(flatten(load("strings.json")))


def test_every_language_file_is_tested() -> None:
    assert {path.stem for path in (COMPONENT / "translations").glob("*.json")} == set(LANGUAGES)


def test_english_equals_strings_json() -> None:
    assert load("translations/en.json") == load("strings.json")


@pytest.mark.parametrize("language", LANGUAGES)
def test_languages_have_the_same_texts(language: str) -> None:
    texts = dict(flatten(load(f"translations/{language}.json")))
    assert texts.keys() == STRINGS.keys()
    for key, text in texts.items():
        assert text.strip(), f"{key} is empty"
        assert set(re.findall(r"{\w+}", text)) == set(re.findall(r"{\w+}", STRINGS[key])), key


@pytest.mark.parametrize(
    ("platform", "descriptions"),
    [
        ("sensor", "SENSORS"),
        ("binary_sensor", "BINARY_SENSORS"),
        ("button", "BUTTONS"),
        ("number", "NUMBERS"),
        ("switch", "SWITCHES"),
    ],
)
def test_entities_match_their_translations(platform: str, descriptions: str) -> None:
    """The English name equals the name in the code, otherwise new installations get other entity IDs."""
    module = importlib.import_module(f"{mgc_mower.__name__}.{platform}")
    in_code = {item.translation_key: item.name for item in getattr(module, descriptions)}
    translated = {key: value["name"] for key, value in load("strings.json")["entity"][platform].items()}
    assert in_code == translated


def test_manifest_version_is_the_newest_changelog_entry() -> None:
    changelog = (COMPONENT.parents[1] / "CHANGELOG.md").read_text(encoding="utf-8")
    # The date may follow on the same line or stand below the heading.
    newest = re.search(r"^### (\d+\.\d+\.\d+\S*)(?: – \d{4}-\d{2}-\d{2})?$", changelog, re.MULTILINE)
    assert newest, "no version heading like '### 1.2.3' or '### 1.2.3 – 2026-01-31'"
    assert load("manifest.json")["version"] == newest[1]
