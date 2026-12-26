"""One failing device, or a failing device list, must not block the others."""

from datetime import timedelta
from http import HTTPStatus
from typing import Any

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.moen_smart_water_network import async_remove_config_entry_device
from custom_components.moen_smart_water_network.const import DOMAIN
from custom_components.moen_smart_water_network.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.moen_smart_water_network.moen_api.const import (
    API_BASE_URL_V3,
    FN_DEVICE_LIST,
    FN_SHADOW_GET,
)

from .conftest import (
    IRRIGATION_DEVICE,
    IRRIGATION_DUID,
    SUMP_PUMP_DUID,
    FakeMoenCloud,
    load_json,
)

DEVICES_URL = f"{API_BASE_URL_V3}/devices"
IRRIGATION_URL = f"{API_BASE_URL_V3}/device/{IRRIGATION_DUID}"
SUMP_PUMP_URL = f"{API_BASE_URL_V3}/device/{SUMP_PUMP_DUID}"


def _replace_get(mocker: AiohttpClientMocker, url: str, **response: Any) -> None:
    """Replace a mocked GET; the mocker otherwise answers with the first match."""
    mocker._mocks = [m for m in mocker._mocks if str(m._url) != url]
    mocker.get(url, **response)


def _fail(mocker: AiohttpClientMocker, url: str) -> None:
    _replace_get(mocker, url, status=HTTPStatus.INTERNAL_SERVER_ERROR)


async def _setup(hass: HomeAssistant, config_entry) -> None:
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()


async def _restart(hass: HomeAssistant, config_entry) -> None:
    await hass.config_entries.async_reload(config_entry.entry_id)
    await hass.async_block_till_done()


async def _wait_for_retry(hass: HomeAssistant) -> None:
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=5, seconds=1))
    await hass.async_block_till_done(wait_background_tasks=True)


def _connected(hass: HomeAssistant, duid: str) -> str | None:
    """Return the state of a device's Connected entity."""
    entity_id = er.async_get(hass).async_get_entity_id(
        "binary_sensor", DOMAIN, f"{duid}_connected"
    )
    state = hass.states.get(entity_id) if entity_id else None
    return state.state if state else None


async def test_failing_device_does_not_block_others(
    hass: HomeAssistant, config_entry, moen_cloud: FakeMoenCloud, aioclient_mock
) -> None:
    """The sump pump loads without the sprinkler, which returns by itself."""
    _fail(aioclient_mock, IRRIGATION_URL)
    await _setup(hass, config_entry)

    assert config_entry.state is ConfigEntryState.LOADED
    assert _connected(hass, SUMP_PUMP_DUID) == STATE_ON
    assert _connected(hass, IRRIGATION_DUID) is None

    await _wait_for_retry(hass)
    assert _connected(hass, IRRIGATION_DUID) is None

    _replace_get(aioclient_mock, IRRIGATION_URL, json=IRRIGATION_DEVICE)
    await _wait_for_retry(hass)
    assert _connected(hass, IRRIGATION_DUID) == STATE_ON
    assert _connected(hass, SUMP_PUMP_DUID) == STATE_ON


async def test_all_devices_failing_retries_setup(
    hass: HomeAssistant, config_entry, moen_cloud: FakeMoenCloud, aioclient_mock
) -> None:
    """With nothing working, Home Assistant retries the whole entry."""
    _fail(aioclient_mock, IRRIGATION_URL)
    moen_cloud.failing.add(FN_SHADOW_GET)
    await _setup(hass, config_entry)
    assert config_entry.state is ConfigEntryState.SETUP_RETRY


@pytest.mark.parametrize("app_api_works", [True, False])
async def test_restart_while_device_list_fails(
    hass: HomeAssistant,
    config_entry,
    moen_cloud: FakeMoenCloud,
    aioclient_mock,
    *,
    app_api_works: bool,
) -> None:
    """After a restart with /v3/devices failing, working devices still load."""
    await _setup(hass, config_entry)
    _fail(aioclient_mock, DEVICES_URL)
    _fail(aioclient_mock, IRRIGATION_URL)
    if app_api_works:
        _fail(aioclient_mock, SUMP_PUMP_URL)
    else:
        moen_cloud.failing.add(FN_DEVICE_LIST)
        _replace_get(
            aioclient_mock, SUMP_PUMP_URL, json=load_json("v3_device_sump_pump.json")
        )
    await _restart(hass, config_entry)

    assert config_entry.state is ConfigEntryState.LOADED
    assert _connected(hass, SUMP_PUMP_DUID) == STATE_ON
    assert _connected(hass, IRRIGATION_DUID) == "unavailable"

    # The unavailable sprinkler is still on the account, so it can't be deleted.
    sprinkler = next(
        device
        for device in dr.async_entries_for_config_entry(
            dr.async_get(hass), config_entry.entry_id
        )
        if (DOMAIN, IRRIGATION_DUID) in device.identifiers
    )
    assert not await async_remove_config_entry_device(hass, config_entry, sprinkler)

    # Diagnostics still download, and show why the list failed.
    diagnostics = await async_get_config_entry_diagnostics(hass, config_entry)
    assert "500" in diagnostics["devices"]["error"]
    assert SUMP_PUMP_DUID in diagnostics["coordinators"]

    # The sprinkler returns by itself, even if the list is still failing.
    _replace_get(aioclient_mock, IRRIGATION_URL, json=IRRIGATION_DEVICE)
    await _wait_for_retry(hass)
    assert _connected(hass, IRRIGATION_DUID) == STATE_ON
    assert _connected(hass, SUMP_PUMP_DUID) == STATE_ON


async def test_device_list_and_fallbacks_failing_retries_setup(
    hass: HomeAssistant, config_entry, moen_cloud: FakeMoenCloud, aioclient_mock
) -> None:
    """With no way to find any device, Home Assistant retries the entry."""
    _fail(aioclient_mock, DEVICES_URL)
    moen_cloud.failing.add(FN_DEVICE_LIST)
    await _setup(hass, config_entry)
    assert config_entry.state is ConfigEntryState.SETUP_RETRY
    assert "/v3/devices" in config_entry.reason


async def test_one_rejected_device_does_not_block_others(
    hass: HomeAssistant, config_entry, moen_cloud: FakeMoenCloud, aioclient_mock
) -> None:
    """A device the account may no longer read is treated as unavailable."""
    await _setup(hass, config_entry)
    _fail(aioclient_mock, DEVICES_URL)
    _replace_get(aioclient_mock, IRRIGATION_URL, status=HTTPStatus.FORBIDDEN)
    await _restart(hass, config_entry)
    assert config_entry.state is ConfigEntryState.LOADED
    assert _connected(hass, SUMP_PUMP_DUID) == STATE_ON
