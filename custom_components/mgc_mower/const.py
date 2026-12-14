"""Constants for the MGC Mower integration."""

from __future__ import annotations

from datetime import timedelta

from aiohttp import ClientTimeout

DOMAIN = "mgc_mower"

CONF_API_HOST = "api_host"
CONF_BEARER_TOKEN = "bearer_token"
CONF_USERNAME = "username"
CONF_PASSWORD = "password"
CONF_AREA_CODE = "area_code"
CONF_SCAN_INTERVAL = "scan_interval"

# Option: notify once about each unknown event_code (asks the user to report it).
CONF_NOTIFY_UNKNOWN_EVENT_CODES = "notify_unknown_event_codes"
DEFAULT_NOTIFY_UNKNOWN_EVENT_CODES = True

DEFAULT_NAME = "MGC Mower"
DEFAULT_API_HOST = "api.anthbot.com"
DEFAULT_AREA_CODE = "32"

DEFAULT_SCAN_INTERVAL = 30
DEFAULT_SCAN_INTERVAL_DELTA = timedelta(seconds=DEFAULT_SCAN_INTERVAL)

# Timeout for every cloud request. The cloud normally answers within 0.2 s;
# a short limit keeps a slow network at Home Assistant startup from blocking
# the setup for long. connect covers DNS lookup and opening the connection.
REQUEST_TIMEOUT = ClientTimeout(total=10, connect=5)

# Service names and attributes.
SERVICE_START_FULL_MOW = "start_full_mow"
SERVICE_STOP_MOW = "stop_mow"
SERVICE_SET_MOW_HEIGHT = "set_mow_height"
SERVICE_RETURN_TO_DOCK = "return_to_dock"
SERVICE_SET_VOICE_VOLUME = "set_voice_volume"
SERVICE_SET_CUSTOM_MOWING_DIRECTION = "set_custom_mowing_direction"
SERVICE_START_ZONE_MOW = "start_zone_mow"
SERVICE_START_AUTO_ZONE_MOW = "start_auto_zone_mow"
SERVICE_SET_MOWING_SCHEDULE = "set_mowing_schedule"

ATTR_SERIAL_NUMBER = "serial_number"
ATTR_MOW_HEIGHT = "mow_height"
ATTR_VOICE_VOLUME = "voice_volume"
ATTR_MOW_DIRECTION = "mow_direction"
ATTR_ENABLE_CUSTOM_DIRECTION = "enable_custom_direction"
ATTR_ZONES = "zones"
ATTR_AUTO_ZONES = "auto_zones"
ATTR_SCHEDULE_ENTRIES = "entries"

# Defaults embedded in Handwise mobile app auth flow.
DEFAULT_IOT_REGION = "us-east-1"
DEFAULT_IOT_ENDPOINT = "a2bhy9nr7jkgaj-ats.iot.us-east-1.amazonaws.com"
IOT_ENDPOINT_TEMPLATE = "a2bhy9nr7jkgaj-ats.iot.{region}.amazonaws.com"
CN_NORTHWEST_IOT_ENDPOINT = "a2iw0czxjowiip-ats.iot.cn-northwest-1.amazonaws.com.cn"


# Country list for login (areaCode in Handwise API).
COUNTRY_AREA_CODES: tuple[tuple[str, str], ...] = (
    ("Australia (+61)", "61"),
    ("Austria (+43)", "43"),
    ("Belgium (+32)", "32"),
    ("Brazil (+55)", "55"),
    ("United States / Canada (+1)", "1"),
    ("China (+86)", "86"),
    ("Czech Republic (+420)", "420"),
    ("Denmark (+45)", "45"),
    ("Finland (+358)", "358"),
    ("France (+33)", "33"),
    ("Germany (+49)", "49"),
    ("Greece (+30)", "30"),
    ("Hungary (+36)", "36"),
    ("India (+91)", "91"),
    ("Ireland (+353)", "353"),
    ("Italy (+39)", "39"),
    ("Japan (+81)", "81"),
    ("Luxembourg (+352)", "352"),
    ("Mexico (+52)", "52"),
    ("Netherlands (+31)", "31"),
    ("New Zealand (+64)", "64"),
    ("Norway (+47)", "47"),
    ("Poland (+48)", "48"),
    ("Portugal (+351)", "351"),
    ("Romania (+40)", "40"),
    ("Singapore (+65)", "65"),
    ("Slovakia (+421)", "421"),
    ("South Africa (+27)", "27"),
    ("South Korea (+82)", "82"),
    ("Spain (+34)", "34"),
    ("Sweden (+46)", "46"),
    ("Switzerland (+41)", "41"),
    ("Turkey (+90)", "90"),
    ("Ukraine (+380)", "380"),
    ("United Arab Emirates (+971)", "971"),
    ("United Kingdom (+44)", "44"),
)
