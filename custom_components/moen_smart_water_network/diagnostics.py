"""Diagnostics support for Moen."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.diagnostics import async_redact_data

from .const import CLIENT, DOMAIN
from .moen_api import MoenApiError

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant

    from .coordinator import MoenBaseCoordinator
    from .moen_api import MoenApiClient

TO_REDACT = {
    "access_token",
    "refresh_token",
    "id_token",
    "legacyId",
    "federatedIdentity",
    "cognitoIdentityId",
    "email",
    "userId",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    entry_data = hass.data[DOMAIN][entry.entry_id]
    client: MoenApiClient = entry_data[CLIENT]
    devices: list[MoenBaseCoordinator] = entry_data.get("devices", [])

    # The device list can fail while devices still work, which is when
    # diagnostics are most useful.
    try:
        account_devices: Any = await client.async_get_devices()
    except MoenApiError as err:
        account_devices = {"error": str(err)}

    return async_redact_data(
        {
            # Every device on the account, including unsupported types.
            "devices": account_devices,
            "coordinators": {device.id: device.diagnostics() for device in devices},
        },
        TO_REDACT,
    )
