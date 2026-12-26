"""Find the account's devices, even while Moen's device list is failing."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from homeassistant.helpers import device_registry as dr

from .const import DOMAIN
from .coordinator import COORDINATOR_TYPES
from .moen_api import MoenApiAuthenticationError, MoenApiError

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant

    from .moen_api import MoenApiClient

_LOGGER = logging.getLogger(__name__)


async def async_discover_devices(
    hass: HomeAssistant, entry: ConfigEntry, client: MoenApiClient
) -> tuple[list[dict[str, Any]], set[str]]:
    """
    Return the account's devices and the duids of known devices not found.

    ``/v3/devices`` can fail for the whole account while only one device has a
    problem. When it does, use the app API's device list, then ask for each
    device Home Assistant already knows that the app API didn't return. Raises
    the original error if that finds nothing.
    """
    try:
        return (await client.async_get_devices())["devices"], set()
    except MoenApiAuthenticationError:
        raise
    except MoenApiError as err:
        list_error = err

    # Setup has just used the token successfully, so from here on a rejected
    # request is about that one device or API, not the login.
    found = {device["duid"]: device for device in await _async_app_api_devices(client)}
    missing: set[str] = set()
    for duid in _known_duids(hass, entry) - found.keys():
        try:
            found[duid] = await client.async_get_device(duid)
        except MoenApiError as err:
            _LOGGER.debug("Device %s unavailable: %s", duid, err)
            missing.add(duid)

    if not found:
        raise list_error
    _LOGGER.warning(
        "Moen's device list is unavailable, continuing with %d device(s) found "
        "another way: %s",
        len(found),
        list_error,
    )
    return list(found.values()), missing


async def _async_app_api_devices(client: MoenApiClient) -> list[dict[str, Any]]:
    """Return the app API's devices, in the shape of ``/v3/devices`` entries."""
    try:
        devices = await client.async_get_legacy_devices()
    except MoenApiError as err:
        _LOGGER.debug("App API device list unavailable: %s", err)
        return []
    return [
        {
            "duid": device["duid"],
            "clientId": str(device["clientId"]),
            "type": str(device.get("deviceType", "")).lower(),
            "connected": device.get("connected", False),
            "connectivity": {"rssi": device.get("wifiRssi")},
            "firmware": {"version": device.get("firmwareVersion")},
        }
        | ({"nickname": device["nickname"]} if device.get("nickname") else {})
        for device in devices
        if device.get("duid") and device.get("clientId")
    ]


def _known_duids(hass: HomeAssistant, entry: ConfigEntry) -> set[str]:
    """Return the duids of the supported devices set up earlier for this entry."""
    return {
        identifier[1]
        for device in dr.async_entries_for_config_entry(
            dr.async_get(hass), entry.entry_id
        )
        if device.model_id in COORDINATOR_TYPES
        for identifier in device.identifiers
        if identifier[0] == DOMAIN
    }
