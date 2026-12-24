"""Tests of the event code table, the issue link and the notification texts."""

from __future__ import annotations

from pathlib import Path
import re
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from custom_components.mgc_mower import event_codes

REPO = Path(__file__).parents[1]
UNKNOWN_CODE = 9999
LINK_VALUES: dict[str, Any] = {
    "code": UNKNOWN_CODE,
    "previous_code": 23,
    "seen_at": "2026-07-01 12:00 (UTC+02:00)",
    "mode": "charge",
    "model": "MGC1000",
    "firmware": "ui_board 0.3.5",
    "integration_version": "0.3.0",
    "ha_version": "2026.12.0",
}


def link_fields(**changes: Any) -> dict[str, str]:
    """Build the issue link and return its fields as GitHub reads them."""
    parts = urlsplit(event_codes.build_issue_url(**LINK_VALUES | changes))
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == f"{event_codes.REPO_URL}/issues/new"
    return {key: value for key, (value,) in parse_qs(parts.query, strict_parsing=True).items()}


@pytest.mark.parametrize("value", [0, "0", " 0 ", 0.0, None, "", " ", "text", True, False, 4.5, [], {}])
def test_no_event_is_never_reported(value: Any) -> None:
    assert event_codes.is_reportable_event_code(value) is False


@pytest.mark.parametrize("value", [UNKNOWN_CODE, str(UNKNOWN_CODE), float(UNKNOWN_CODE), -1])
def test_unknown_code_is_reported(value: Any) -> None:
    assert event_codes.is_reportable_event_code(value) is True
    assert event_codes.is_known_event_code(value) is False
    assert event_codes.event_code_description(value) is None


def test_known_codes_are_not_reported() -> None:
    for code, text in event_codes.KNOWN_EVENT_CODES.items():
        for value in (code, str(code), float(code)):
            assert event_codes.is_known_event_code(value) is True
            assert event_codes.is_reportable_event_code(value) is False
            assert event_codes.event_code_description(value) == text


def test_known_codes_match_the_documented_table() -> None:
    table = (REPO / "extras" / "event_codes" / "README.md").read_text(encoding="utf-8")
    documented = {
        int(code): text for code, text in re.findall(r"^\| (\d+) \| (.+?) \|", table, re.MULTILINE) if text != "unknown"
    }
    assert documented.keys() == event_codes.KNOWN_EVENT_CODES.keys()
    for code, text in event_codes.KNOWN_EVENT_CODES.items():
        assert documented[code].startswith(text), code


def test_issue_link_fills_in_the_form() -> None:
    fields = link_fields()
    assert fields == {
        "template": "unknown_event_code.yml",
        "title": "Unknown event_code 9999",
        "event_code": "9999",
        "previous_code": "23",
        "seen_at": "2026-07-01 12:00 (UTC+02:00)",
        "mode": "charge",
        "model": "MGC1000",
        "firmware": "ui_board 0.3.5",
        "versions": "0.3.0 / 2026.12.0",
    }
    form = (REPO / ".github" / "ISSUE_TEMPLATE" / fields["template"]).read_text(encoding="utf-8")
    form_ids = set(re.findall(r"^    id: (\w+)$", form, re.MULTILINE))
    assert fields.keys() - {"template", "title"} <= form_ids


def test_issue_link_leaves_out_missing_values_and_stays_short() -> None:
    fields = link_fields(previous_code=None, mode=None, firmware="", model="ä&=#" * 500)
    assert not {"previous_code", "mode", "firmware"} & fields.keys()
    assert fields["model"] == "ä&=#" * 50


def test_firmware_line_takes_only_plain_values() -> None:
    versions = {"ui_board": "0.3.5", "motor_board": 12, "empty": "", "none": None, "nested": {"a": 1}, 5: "x"}
    assert event_codes.format_firmware(versions) == "ui_board 0.3.5, motor_board 12"
    assert event_codes.format_firmware(None) == ""


def texts(language: str | None) -> tuple[str, str]:
    return event_codes.notification_texts(
        language, name="Lawn {1} 100 %", code=UNKNOWN_CODE, time="2026-07-01 12:00", issue_url="https://example.com/i"
    )


@pytest.mark.parametrize("language", ["en", "de", "fr"])
def test_notification_contains_everything_the_user_needs(language: str) -> None:
    title, message = texts(language)
    assert "9999" in title
    links = ("(https://example.com/i)", f"({event_codes.GUIDE_URL})")
    for part in ("**Lawn {1} 100 %**", "**9999**", "2026-07-01 12:00", *links):
        assert part in message


def test_notification_language() -> None:
    english, german, french = texts("en"), texts("de"), texts("fr")
    assert len({english, german, french}) == 3
    assert texts("de-CH") == texts("DE") == german
    assert texts("fr_CA") == french
    assert texts(None) == texts("") == texts("nl") == english
