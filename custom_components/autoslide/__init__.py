"""Autoslide automatic doors, through the Autoslide cloud."""

from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import AutoslideApi
from .const import CONF_DEVICE_ID, CONF_REFRESH_TOKEN
from .coordinator import AutoslideConfigEntry, AutoslideCoordinator

PLATFORMS = [Platform.COVER, Platform.LOCK, Platform.SELECT, Platform.SWITCH]


async def async_setup_entry(hass: HomeAssistant, entry: AutoslideConfigEntry) -> bool:
    """Set up one Autoslide account."""

    @callback
    def save_token(token: str) -> None:
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_REFRESH_TOKEN: token}
        )

    api = AutoslideApi(
        async_get_clientsession(hass),
        entry.data[CONF_DEVICE_ID],
        entry.data[CONF_REFRESH_TOKEN],
        save_token,
    )
    coordinator = AutoslideCoordinator(hass, entry, api)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    entry.async_on_unload(coordinator.async_stop_timers)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_create_background_task(
        hass, coordinator.async_listen(), "autoslide live updates"
    )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: AutoslideConfigEntry) -> bool:
    """Unload an account."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
