"""MGC Mower integration for Anthbot-platform MGC robotic mowers (Redkey, Handwise, Anthbot)."""

from __future__ import annotations

import asyncio
from datetime import timedelta
import logging

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady, ServiceValidationError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import floor_registry as fr
from homeassistant.helpers import label_registry as lr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.group import expand_entity_ids
from homeassistant.loader import async_get_integration

from .api import HandwiseCloudApiClient, HandwiseGenieApiError, HandwiseShadowApiClient
from .const import (
    ATTR_AUTO_ZONES,
    ATTR_ENABLE_CUSTOM_DIRECTION,
    ATTR_MOW_DIRECTION,
    ATTR_MOW_HEIGHT,
    ATTR_SCHEDULE_ENTRIES,
    ATTR_SERIAL_NUMBER,
    ATTR_VOICE_VOLUME,
    ATTR_ZONES,
    CONF_API_HOST,
    CONF_AREA_CODE,
    CONF_BEARER_TOKEN,
    CONF_PASSWORD,
    CONF_SCAN_INTERVAL,
    CONF_USERNAME,
    DEFAULT_AREA_CODE,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    SERVICE_RETURN_TO_DOCK,
    SERVICE_START_AUTO_ZONE_MOW,
    SERVICE_SET_CUSTOM_MOWING_DIRECTION,
    SERVICE_SET_MOW_HEIGHT,
    SERVICE_SET_MOWING_SCHEDULE,
    SERVICE_SET_VOICE_VOLUME,
    SERVICE_START_FULL_MOW,
    SERVICE_START_ZONE_MOW,
    SERVICE_STOP_MOW,
)
from .coordinator import HandwiseGenieDataUpdateCoordinator
from .event_notice import UnknownEventCodeWatcher, async_get_notified_event_codes
from .schedule import (
    DIRECTIONS,
    MAX_CUTTER_HEIGHT,
    MIN_CUTTER_HEIGHT,
    WEEKDAYS,
    build_schedule_command,
)
from .zones import auto_zones, manual_zones

PLATFORMS = [
    "sensor",
    "binary_sensor",
    "button",
    "lawn_mower",
    "number",
    "switch",
]
_LOGGER = logging.getLogger(__name__)
VALID_MOW_HEIGHTS = list(range(30, 75, 5))
# Everything a service call can name a mower with. The area, floor, label, device and exclude keys
# come from the target picker of Home Assistant and pass the service schemas as extra keys.
TARGET_KEYS: tuple[str, ...] = (
    ATTR_SERIAL_NUMBER,
    "entity_id",
    "device_id",
    "area_id",
    "floor_id",
    "label_id",
    "exclude",
)
LEGACY_ENTITY_SUFFIXES: tuple[str, ...] = (
    "enable_custom_mowing_direction",
    "custom_mowing_direction_enable",
    "custom_mowing_direction_enabled_button",
    "mow_count",
    "last_service_command_state",
)


def _all_coordinators(hass: HomeAssistant) -> list[HandwiseGenieDataUpdateCoordinator]:
    entries = hass.data.get(DOMAIN, {})
    coordinators: list[HandwiseGenieDataUpdateCoordinator] = []
    for entry_coordinators in entries.values():
        coordinators.extend(entry_coordinators)
    return coordinators


def _target_ids(target: dict, key: str) -> list:
    """Return the ids given for one target key ("none" is Home Assistant's empty target)."""
    value = target.get(key)
    if value is None or value == "none":
        return []
    return value if isinstance(value, list) else [value]


def _expand_groups(hass: HomeAssistant, entity_ids: list[str]) -> list[str]:
    """Replace groups by their members, but keep a group that does not exist.

    The helper of Home Assistant drops such a group, and the call would look complete.
    """
    expanded: list[str] = []
    pending = list(entity_ids)
    seen: set[str] = set()
    while pending:
        entity_id = pending.pop(0)
        if entity_id in seen:
            continue
        seen.add(entity_id)
        if not entity_id.startswith("group."):
            expanded.extend(expand_entity_ids(hass, [entity_id]))
            continue
        state = hass.states.get(entity_id)
        if state is None or "entity_id" not in state.attributes:
            expanded.append(entity_id)
        else:
            pending.extend(state.attributes["entity_id"])
    return expanded


def _device_serials(hass: HomeAssistant, device_id: str | None) -> set[str]:
    """Return the mower serial number of a device, empty if it is no mower of this integration."""
    device = dr.async_get(hass).async_get(device_id) if device_id else None
    if device is None:
        return set()
    return {
        identifier[1] for identifier in device.identifiers if identifier[0] == DOMAIN
    }


def _is_mower_in(
    hass: HomeAssistant,
    serial_number: str,
    *,
    areas: set[str],
    floors: set[str],
    labels: set[str],
    include_hidden: bool,
) -> bool:
    """Return whether an area, floor or label covers the lawn mower entity of a mower.

    Same as for the built-in lawn_mower actions: the area of the entity wins over the
    area of its device, and hidden entities are only found by their id.
    """
    entity_registry = er.async_get(hass)
    entity_id = entity_registry.async_get_entity_id(
        "lawn_mower", DOMAIN, f"{serial_number}_lawn_mower"
    )
    entity = entity_registry.async_get(entity_id) if entity_id else None
    if entity is None or (entity.hidden_by is not None and not include_hidden):
        return False
    device = (
        dr.async_get(hass).async_get(entity.device_id) if entity.device_id else None
    )
    area_id = entity.area_id or (device.area_id if device else None)
    area = ar.async_get(hass).async_get_area(area_id) if area_id else None
    mower_labels = set(entity.labels)
    if device is not None:
        mower_labels |= device.labels
    if area is not None:
        mower_labels |= area.labels
    return (
        area_id in areas
        or (area is not None and area.floor_id in floors)
        or not labels.isdisjoint(mower_labels)
    )


def _serials_in_target(
    hass: HomeAssistant,
    target: dict,
    serial_numbers: set[str],
    *,
    include_hidden: bool = False,
) -> tuple[set[str], list[str]]:
    """Return which of the mowers a target names, and the named items that are none of them."""
    found: set[str] = set()
    unknown: list[str] = []

    def add(key: str, item: str, serials: set[str]) -> None:
        if serials & serial_numbers:
            found.update(serials & serial_numbers)
        else:
            unknown.append(f"{key} '{item}'")

    for serial_number in _target_ids(target, ATTR_SERIAL_NUMBER):
        add(ATTR_SERIAL_NUMBER, serial_number, {serial_number})
    # The registry also knows entities that are unavailable and have no attributes.
    entity_registry = er.async_get(hass)
    for entity_id in _expand_groups(hass, _target_ids(target, "entity_id")):
        entity = entity_registry.async_get(entity_id)
        is_ours = entity is not None and entity.platform == DOMAIN
        add(
            "entity_id",
            entity_id,
            _device_serials(hass, entity.device_id) if is_ours else set(),
        )
    for device_id in _target_ids(target, "device_id"):
        add("device_id", device_id, _device_serials(hass, device_id))

    # An area without a mower is fine next to another target, one that does not exist is not.
    for key, get_entry in (
        ("area_id", ar.async_get(hass).async_get_area),
        ("floor_id", fr.async_get(hass).async_get_floor),
        ("label_id", lr.async_get(hass).async_get_label),
    ):
        unknown.extend(
            f"{key} '{item}'"
            for item in _target_ids(target, key)
            if get_entry(item) is None
        )
    areas = set(_target_ids(target, "area_id"))
    floors = set(_target_ids(target, "floor_id"))
    labels = set(_target_ids(target, "label_id"))
    if areas or floors or labels:
        found.update(
            serial_number
            for serial_number in serial_numbers
            if _is_mower_in(
                hass,
                serial_number,
                areas=areas,
                floors=floors,
                labels=labels,
                include_hidden=include_hidden,
            )
        )
    return found, unknown


def _find_target_coordinators(
    hass: HomeAssistant, service_data: dict
) -> tuple[list[HandwiseGenieDataUpdateCoordinator], list[str]]:
    """Return the mowers a service call is meant for, and the named items that are no mower.

    A call without any target goes to all mowers. A target that does not lead to a
    mower is an error, it must never widen the call to all mowers.
    """
    coordinators = _all_coordinators(hass)
    if not any(key in service_data for key in TARGET_KEYS):
        return coordinators, []

    serial_numbers = {coordinator.client.serial_number for coordinator in coordinators}
    found, unknown = _serials_in_target(hass, service_data, serial_numbers)
    if exclude := service_data.get("exclude"):
        # Excluding something that is no mower is fine, e.g. a light in the same area.
        found -= _serials_in_target(
            hass, exclude, serial_numbers, include_hidden=True
        )[0]
    if not found:
        what = f"for {', '.join(unknown)}" if unknown else "in the given target"
        raise ServiceValidationError(
            f"No target mower found {what}. No command was sent."
        )
    return [
        coordinator
        for coordinator in coordinators
        if coordinator.client.serial_number in found
    ], unknown


def _resolve_target_coordinators(
    hass: HomeAssistant, service_data: dict
) -> list[HandwiseGenieDataUpdateCoordinator]:
    """Return the mowers of a service call that starts or changes something.

    It is refused completely if only one of the named items is no mower.
    """
    coordinators, unknown = _find_target_coordinators(hass, service_data)
    if unknown:
        raise ServiceValidationError(
            f"No target mower found for {', '.join(unknown)}. No command was sent."
        )
    return coordinators


def _normalize_zone_selector(value: object) -> list[str | int]:
    selectors: list[str | int] = []
    if isinstance(value, int):
        return [value]
    if isinstance(value, str):
        for item in value.split(","):
            candidate = item.strip()
            if not candidate:
                continue
            if candidate.isdigit():
                selectors.append(int(candidate))
            else:
                selectors.append(candidate)
        return selectors
    if isinstance(value, list):
        for item in value:
            selectors.extend(_normalize_zone_selector(item))
    return selectors


def _resolve_manual_zone_ids(
    coordinator: HandwiseGenieDataUpdateCoordinator, selectors: list[str | int]
) -> list[int]:
    zones = manual_zones(coordinator.reported_state)
    by_id = {
        zone_id: zone
        for zone in zones
        if isinstance((zone_id := zone.get("id")), int)
    }
    by_name = {
        zone_name.casefold(): zone
        for zone in zones
        if isinstance((zone_name := zone.get("name")), str) and zone_name
    }

    resolved: list[int] = []
    for selector in selectors:
        zone: dict | None = None
        if isinstance(selector, int):
            zone = by_id.get(selector)
        elif isinstance(selector, str):
            zone = by_name.get(selector.casefold())
            if zone is None and selector.isdigit():
                zone = by_id.get(int(selector))
        zone_id = zone.get("id") if isinstance(zone, dict) else None
        if isinstance(zone_id, int) and zone_id not in resolved:
            resolved.append(zone_id)
    return resolved


def _resolve_auto_zone_points(
    coordinator: HandwiseGenieDataUpdateCoordinator, selectors: list[str | int]
) -> list[list[int]]:
    zones = auto_zones(coordinator.reported_state)
    by_id = {
        zone_id: zone
        for zone in zones
        if isinstance((zone_id := zone.get("id")), int)
    }
    by_name = {
        zone_name.casefold(): zone
        for zone in zones
        if isinstance((zone_name := zone.get("name")), str) and zone_name
    }

    resolved: list[list[int]] = []
    for selector in selectors:
        zone: dict | None = None
        if isinstance(selector, int):
            zone = by_id.get(selector)
        elif isinstance(selector, str):
            zone = by_name.get(selector.casefold())
            if zone is None and selector.isdigit():
                zone = by_id.get(int(selector))

        if not isinstance(zone, dict):
            continue
        x = zone.get("x")
        y = zone.get("y")
        if isinstance(x, int) and isinstance(y, int):
            point = [x, y]
            if point not in resolved:
                resolved.append(point)
    return resolved


async def _async_register_services(hass: HomeAssistant) -> None:
    async def _async_sync_after_command(
        coordinator: HandwiseGenieDataUpdateCoordinator,
    ) -> None:
        await coordinator.client.async_request_all_properties()
        await asyncio.sleep(1)
        await coordinator.async_request_refresh()

    base_schema = vol.Schema(
        {
            vol.Optional(ATTR_SERIAL_NUMBER): vol.Any(cv.string, [cv.string]),
            vol.Optional("entity_id"): vol.Any(cv.entity_id, [cv.entity_id]),
        },
        extra=vol.ALLOW_EXTRA,
    )
    set_height_schema = vol.Schema(
        {
            # The dropdown of the UI sends text ("50"). Float first, so 50.4 is refused, not rounded.
            vol.Required(ATTR_MOW_HEIGHT): vol.All(
                vol.Coerce(float), vol.In(VALID_MOW_HEIGHTS), vol.Coerce(int)
            ),
            vol.Optional(ATTR_SERIAL_NUMBER): vol.Any(cv.string, [cv.string]),
            vol.Optional("entity_id"): vol.Any(cv.entity_id, [cv.entity_id]),
        },
        extra=vol.ALLOW_EXTRA,
    )
    set_voice_volume_schema = vol.Schema(
        {
            vol.Required(ATTR_VOICE_VOLUME): vol.All(
                vol.Coerce(int), vol.Range(min=0, max=100)
            ),
            vol.Optional(ATTR_SERIAL_NUMBER): vol.Any(cv.string, [cv.string]),
            vol.Optional("entity_id"): vol.Any(cv.entity_id, [cv.entity_id]),
        },
        extra=vol.ALLOW_EXTRA,
    )
    set_custom_mowing_direction_schema = vol.Schema(
        {
            vol.Required(ATTR_MOW_DIRECTION): vol.All(
                vol.Coerce(int), vol.Range(min=0, max=180)
            ),
            vol.Optional(ATTR_ENABLE_CUSTOM_DIRECTION, default=True): cv.boolean,
            vol.Optional(ATTR_SERIAL_NUMBER): vol.Any(cv.string, [cv.string]),
            vol.Optional("entity_id"): vol.Any(cv.entity_id, [cv.entity_id]),
        },
        extra=vol.ALLOW_EXTRA,
    )
    zone_schema = vol.Schema(
        {
            vol.Required(ATTR_ZONES): vol.Any(
                vol.Coerce(int), cv.string, [vol.Any(vol.Coerce(int), cv.string)]
            ),
            vol.Optional(ATTR_SERIAL_NUMBER): vol.Any(cv.string, [cv.string]),
            vol.Optional("entity_id"): vol.Any(cv.entity_id, [cv.entity_id]),
        },
        extra=vol.ALLOW_EXTRA,
    )
    schedule_entry_schema = vol.Schema(
        {
            vol.Exclusive("weekday", "weekdays"): vol.In(WEEKDAYS),
            vol.Exclusive("weekdays", "weekdays"): vol.All(
                cv.ensure_list, [vol.In(WEEKDAYS)]
            ),
            vol.Required("start"): cv.time,
            vol.Optional("end"): vol.Any(None, "", cv.time),
            vol.Required("cutter_height"): vol.All(
                vol.Coerce(int), vol.Range(min=MIN_CUTTER_HEIGHT, max=MAX_CUTTER_HEIGHT)
            ),
            vol.Optional("direction", default="perpendicular"): vol.In(DIRECTIONS),
        }
    )
    set_mowing_schedule_schema = vol.Schema(
        {
            vol.Required(ATTR_SCHEDULE_ENTRIES): vol.All(
                cv.ensure_list, [schedule_entry_schema]
            ),
            vol.Optional(ATTR_SERIAL_NUMBER): vol.Any(cv.string, [cv.string]),
            vol.Optional("entity_id"): vol.Any(cv.entity_id, [cv.entity_id]),
        },
        extra=vol.ALLOW_EXTRA,
    )
    auto_zone_schema = vol.Schema(
        {
            vol.Required(ATTR_AUTO_ZONES): vol.Any(
                vol.Coerce(int), cv.string, [vol.Any(vol.Coerce(int), cv.string)]
            ),
            vol.Optional(ATTR_SERIAL_NUMBER): vol.Any(cv.string, [cv.string]),
            vol.Optional("entity_id"): vol.Any(cv.entity_id, [cv.entity_id]),
        },
        extra=vol.ALLOW_EXTRA,
    )

    async def _handle_start_full_mow(service_call) -> None:
        targets = _resolve_target_coordinators(hass, service_call.data)
        if not targets:
            raise HandwiseGenieApiError("No target Handwise mower found")
        for coordinator in targets:
            await coordinator.client.async_publish_service_command(
                cmd="app_state", data=1
            )
            await coordinator.client.async_publish_service_command(
                cmd="mow_start", data=1
            )
            await _async_sync_after_command(coordinator)

    async def _async_halt_targets(service_call, cmd: str) -> None:
        """Send a command that ends mowing to every mower that can be reached.

        An unknown item in the target or a cloud error for one mower must not keep
        the others running, so problems are only reported at the end.
        """
        targets, unknown = _find_target_coordinators(hass, service_call.data)
        if not targets:
            raise HandwiseGenieApiError("No target Handwise mower found")
        reached: list[HandwiseGenieDataUpdateCoordinator] = []
        failures: list[str] = []
        for coordinator in targets:
            try:
                await coordinator.client.async_publish_service_command(cmd=cmd, data=1)
            except HandwiseGenieApiError as err:
                failures.append(f"Mower {coordinator.client.serial_number}: {err}.")
            else:
                reached.append(coordinator)
        for coordinator in reached:
            try:
                await _async_sync_after_command(coordinator)
            except HandwiseGenieApiError as err:
                failures.append(f"Mower {coordinator.client.serial_number}: {err}.")
        if not unknown and not failures:
            return
        message = list(failures)
        if unknown:
            message.insert(0, f"No target mower found for {', '.join(unknown)}.")
        if reached:
            serials = ", ".join(item.client.serial_number for item in reached)
            message.append(f"The command was sent to: {serials}.")
        error = HandwiseGenieApiError if failures else ServiceValidationError
        raise error(" ".join(message))

    async def _handle_stop_mow(service_call) -> None:
        await _async_halt_targets(service_call, "stop_all_tasks")

    async def _handle_return_to_dock(service_call) -> None:
        await _async_halt_targets(service_call, "charge_start")

    async def _handle_set_mow_height(service_call) -> None:
        targets = _resolve_target_coordinators(hass, service_call.data)
        if not targets:
            raise HandwiseGenieApiError("No target Handwise mower found")
        mow_height = int(service_call.data[ATTR_MOW_HEIGHT])
        for coordinator in targets:
            await coordinator.client.async_publish_service_command(
                cmd="param_set",
                data={"cutter_height": mow_height, "rid_switch": 0},
            )
            await _async_sync_after_command(coordinator)

    async def _handle_set_voice_volume(service_call) -> None:
        targets = _resolve_target_coordinators(hass, service_call.data)
        if not targets:
            raise HandwiseGenieApiError("No target Handwise mower found")
        voice_volume = int(service_call.data[ATTR_VOICE_VOLUME])
        for coordinator in targets:
            await coordinator.client.async_publish_service_command(
                cmd="volume_ctl",
                data={"volume": voice_volume},
            )
            await _async_sync_after_command(coordinator)

    async def _handle_set_custom_mowing_direction(service_call) -> None:
        targets = _resolve_target_coordinators(hass, service_call.data)
        if not targets:
            raise HandwiseGenieApiError("No target Handwise mower found")
        mow_direction = int(service_call.data[ATTR_MOW_DIRECTION])
        enable_custom_direction = bool(
            service_call.data.get(ATTR_ENABLE_CUSTOM_DIRECTION, True)
        )
        for coordinator in targets:
            await coordinator.client.async_publish_service_command(
                cmd="param_set",
                data={
                    "mow_head": mow_direction,
                    "enable_adaptive_head": 0 if enable_custom_direction else 1,
                },
            )
            await _async_sync_after_command(coordinator)

    async def _handle_set_mowing_schedule(service_call) -> None:
        """Replace the weekly schedule stored on the mower (R HOME app format)."""
        targets = _resolve_target_coordinators(hass, service_call.data)
        if not targets:
            raise HandwiseGenieApiError("No target Handwise mower found")
        entries = [
            {**entry, "end": entry.get("end") or None}
            for entry in service_call.data[ATTR_SCHEDULE_ENTRIES]
        ]
        try:
            data = build_schedule_command(entries)
        except ValueError as err:
            raise ServiceValidationError(str(err)) from err
        for coordinator in targets:
            await coordinator.client.async_publish_service_command(
                cmd="mow_regular", data=data
            )
            await _async_sync_after_command(coordinator)

    async def _handle_start_zone_mow(service_call) -> None:
        targets = _resolve_target_coordinators(hass, service_call.data)
        if not targets:
            raise HandwiseGenieApiError("No target Handwise mower found")
        selectors = _normalize_zone_selector(service_call.data[ATTR_ZONES])
        for coordinator in targets:
            zone_ids = _resolve_manual_zone_ids(coordinator, selectors)
            if not zone_ids:
                raise HandwiseGenieApiError(
                    f"No matching zones found for mower {coordinator.client.serial_number}"
                )
            await coordinator.client.async_publish_service_command(
                cmd="custom_area_mow_start",
                data={"id": zone_ids},
            )
            await _async_sync_after_command(coordinator)

    async def _handle_start_auto_zone_mow(service_call) -> None:
        targets = _resolve_target_coordinators(hass, service_call.data)
        if not targets:
            raise HandwiseGenieApiError("No target Handwise mower found")
        selectors = _normalize_zone_selector(service_call.data[ATTR_AUTO_ZONES])
        for coordinator in targets:
            points = _resolve_auto_zone_points(coordinator, selectors)
            if not points:
                raise HandwiseGenieApiError(
                    f"No matching auto-zones found for mower {coordinator.client.serial_number}"
                )
            await coordinator.client.async_publish_service_command(
                cmd="region_mow_start",
                data={"points": points},
            )
            await _async_sync_after_command(coordinator)

    if not hass.services.has_service(DOMAIN, SERVICE_START_FULL_MOW):
        hass.services.async_register(
            DOMAIN,
            SERVICE_START_FULL_MOW,
            _handle_start_full_mow,
            schema=base_schema,
        )
    if not hass.services.has_service(DOMAIN, SERVICE_STOP_MOW):
        hass.services.async_register(
            DOMAIN, SERVICE_STOP_MOW, _handle_stop_mow, schema=base_schema
        )
    if not hass.services.has_service(DOMAIN, SERVICE_RETURN_TO_DOCK):
        hass.services.async_register(
            DOMAIN,
            SERVICE_RETURN_TO_DOCK,
            _handle_return_to_dock,
            schema=base_schema,
        )
    if not hass.services.has_service(DOMAIN, SERVICE_SET_MOW_HEIGHT):
        hass.services.async_register(
            DOMAIN,
            SERVICE_SET_MOW_HEIGHT,
            _handle_set_mow_height,
            schema=set_height_schema,
        )
    if not hass.services.has_service(DOMAIN, SERVICE_SET_VOICE_VOLUME):
        hass.services.async_register(
            DOMAIN,
            SERVICE_SET_VOICE_VOLUME,
            _handle_set_voice_volume,
            schema=set_voice_volume_schema,
        )
    if not hass.services.has_service(DOMAIN, SERVICE_SET_CUSTOM_MOWING_DIRECTION):
        hass.services.async_register(
            DOMAIN,
            SERVICE_SET_CUSTOM_MOWING_DIRECTION,
            _handle_set_custom_mowing_direction,
            schema=set_custom_mowing_direction_schema,
        )
    if not hass.services.has_service(DOMAIN, SERVICE_START_ZONE_MOW):
        hass.services.async_register(
            DOMAIN,
            SERVICE_START_ZONE_MOW,
            _handle_start_zone_mow,
            schema=zone_schema,
        )
    if not hass.services.has_service(DOMAIN, SERVICE_START_AUTO_ZONE_MOW):
        hass.services.async_register(
            DOMAIN,
            SERVICE_START_AUTO_ZONE_MOW,
            _handle_start_auto_zone_mow,
            schema=auto_zone_schema,
        )
    if not hass.services.has_service(DOMAIN, SERVICE_SET_MOWING_SCHEDULE):
        hass.services.async_register(
            DOMAIN,
            SERVICE_SET_MOWING_SCHEDULE,
            _handle_set_mowing_schedule,
            schema=set_mowing_schedule_schema,
        )


def _async_cleanup_legacy_entities(
    hass: HomeAssistant, entry: ConfigEntry, serial_number: str
) -> None:
    """Remove legacy entities superseded or removed by integration updates."""
    entity_registry = er.async_get(hass)
    for entry_reg in er.async_entries_for_config_entry(entity_registry, entry.entry_id):
        if entry_reg.domain not in {"button", "binary_sensor", "sensor"}:
            continue
        unique_id = entry_reg.unique_id
        if not isinstance(unique_id, str):
            continue
        if not unique_id.startswith(f"{serial_number}_"):
            continue
        if any(unique_id.endswith(suffix) for suffix in LEGACY_ENTITY_SUFFIXES):
            entity_registry.async_remove(entry_reg.entity_id)


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Set up the Handwise MGC01 integration."""
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Handwise MGC01 from a config entry."""
    session = async_get_clientsession(hass)
    account_client = HandwiseCloudApiClient(
        session=session,
        host=entry.data[CONF_API_HOST],
        bearer_token=entry.data.get(CONF_BEARER_TOKEN),
    )

    try:
        username = entry.data.get(CONF_USERNAME)
        password = entry.data.get(CONF_PASSWORD)
        if isinstance(username, str) and isinstance(password, str):
            await account_client.async_login(
                username=username,
                password=password,
                area_code=str(entry.data.get(CONF_AREA_CODE, DEFAULT_AREA_CODE)),
            )
        devices = await account_client.async_get_bound_devices()
    except HandwiseGenieApiError as err:
        raise ConfigEntryNotReady(str(err)) from err
    if not devices:
        raise ConfigEntryNotReady("No Handwise devices found for this account")

    coordinators: list[HandwiseGenieDataUpdateCoordinator] = []
    for device in devices:
        if device.is_owner is False:
            _LOGGER.warning(
                "Device %s (%s) is not owned by this account; control commands may be rejected with 403",
                device.alias,
                device.serial_number,
            )

        region_name: str | None = None
        iot_endpoint: str | None = None
        try:
            device_region = await account_client.async_get_device_region(
                device.serial_number
            )
            region_name = device_region.region_name
            iot_endpoint = device_region.iot_endpoint
        except HandwiseGenieApiError as err:
            _LOGGER.warning(
                "Failed to fetch region metadata for %s (%s), using defaults: %s",
                device.alias,
                device.serial_number,
                err,
            )

        try:
            fallback_region = await account_client.async_get_device_presigned_region(
                device.serial_number
            )
            if fallback_region:
                if not region_name:
                    region_name = fallback_region
                if not iot_endpoint and not fallback_region.startswith("cn"):
                    iot_endpoint = (
                        HandwiseShadowApiClient.build_default_iot_endpoint_for_region(
                            fallback_region
                        )
                    )
                elif iot_endpoint and not fallback_region.startswith("cn"):
                    endpoint_region = HandwiseShadowApiClient.guess_region_from_endpoint(
                        iot_endpoint
                    )
                    if endpoint_region and endpoint_region != fallback_region:
                        iot_endpoint = (
                            HandwiseShadowApiClient.build_default_iot_endpoint_for_region(
                                fallback_region
                            )
                        )
                        region_name = fallback_region
                        _LOGGER.debug(
                            "Overriding mismatched region metadata for %s (%s): fallback_region=%s endpoint=%s",
                            device.alias,
                            device.serial_number,
                            fallback_region,
                            iot_endpoint,
                        )
                _LOGGER.debug(
                    "Resolved region metadata for %s (%s): region=%s endpoint=%s",
                    device.alias,
                    device.serial_number,
                    region_name,
                    iot_endpoint,
                )
        except HandwiseGenieApiError as err:
            _LOGGER.debug(
                "Presigned-url fallback region lookup failed for %s (%s): %s",
                device.alias,
                device.serial_number,
                err,
            )

        iot_credentials = None
        try:
            iot_credentials = await account_client.async_get_device_iot_credentials(
                device.serial_number
            )
            region_name = iot_credentials.region_name
            iot_endpoint = iot_credentials.endpoint
            _LOGGER.debug(
                "Resolved temporary IoT credentials for %s (%s): region=%s endpoint=%s",
                device.alias,
                device.serial_number,
                region_name,
                iot_endpoint,
            )
        except HandwiseGenieApiError as err:
            _LOGGER.warning(
                "Failed to fetch temporary IoT credentials for %s (%s), trying again with the first status request: %s",
                device.alias,
                device.serial_number,
                err,
            )

        shadow_client = HandwiseShadowApiClient(
            session=session,
            serial_number=device.serial_number,
            region_name=region_name,
            iot_endpoint=iot_endpoint,
            account_client=account_client,
            iot_credentials=iot_credentials,
            device_model=device.model,
        )
        _async_cleanup_legacy_entities(hass, entry, device.serial_number)
        coordinator = HandwiseGenieDataUpdateCoordinator(
            hass,
            config_entry=entry,
            account_client=account_client,
            client=shadow_client,
            device=device,
            update_interval=timedelta(
                seconds=entry.data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
            ),
        )
        # A failed first fetch raises ConfigEntryNotReady: Home Assistant does not
        # wait for it at startup and retries the setup later. Entities are only
        # created from a complete first fetch, so none of them go missing.
        await coordinator.async_config_entry_first_refresh()
        coordinators.append(coordinator)

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinators
    await _async_register_services(hass)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await _async_watch_event_codes(hass, entry, coordinators)
    return True


async def _async_watch_event_codes(
    hass: HomeAssistant,
    entry: ConfigEntry,
    coordinators: list[HandwiseGenieDataUpdateCoordinator],
) -> None:
    """Notify once about each unknown event_code (can be turned off in the options)."""
    notified = await async_get_notified_event_codes(hass)
    integration = await async_get_integration(hass, DOMAIN)
    version = str(integration.version or "unknown")
    for coordinator in coordinators:
        watcher = UnknownEventCodeWatcher(hass, entry, coordinator, notified, version)
        entry.async_on_unload(coordinator.async_add_listener(watcher.async_check))
        watcher.async_check()


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload Handwise MGC01 config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        hass.data[DOMAIN].pop(entry.entry_id)
        if not hass.data[DOMAIN]:
            for service_name in (
                SERVICE_START_FULL_MOW,
                SERVICE_STOP_MOW,
                SERVICE_RETURN_TO_DOCK,
                SERVICE_SET_MOW_HEIGHT,
                SERVICE_SET_VOICE_VOLUME,
                SERVICE_SET_CUSTOM_MOWING_DIRECTION,
                SERVICE_START_ZONE_MOW,
                SERVICE_START_AUTO_ZONE_MOW,
                SERVICE_SET_MOWING_SCHEDULE,
            ):
                if hass.services.has_service(DOMAIN, service_name):
                    hass.services.async_remove(DOMAIN, service_name)
    return unloaded
