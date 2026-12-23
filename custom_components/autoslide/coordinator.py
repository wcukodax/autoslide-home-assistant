"""Keep door states up to date."""

from __future__ import annotations

import asyncio
from datetime import datetime
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    CANCEL_REASONS,
    COMMAND_CANCELLED,
    DEVICE_DOOR,
    DEVICE_MODE,
    DOOR_OPEN,
    MODE_AUTO,
    MODE_HOLD_OPEN,
    STATE_CODES,
    STATE_UNKNOWN,
    AutoslideApi,
    AutoslideAuthError,
    AutoslideError,
    read_state,
)
from .const import DOMAIN, UPDATE_INTERVAL

_LOGGER = logging.getLogger(__name__)

OPEN_FOR = 5  # seconds to stay open when opening by way of Hold open

COMMAND_TIMEOUT = 24  # seconds; the web app waits this long too

type AutoslideConfigEntry = ConfigEntry[AutoslideCoordinator]


class AutoslideCoordinator(DataUpdateCoordinator[dict[str, dict[str, Any]]]):
    """Combine live updates with an occasional poll."""

    config_entry: AutoslideConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: AutoslideConfigEntry, api: AutoslideApi
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=UPDATE_INTERVAL,
        )
        self.api = api
        # The lock state each door is on its way to.
        self.pending: dict[str, str] = {}
        self._timers: dict[str, CALLBACK_TYPE] = {}

    async def _async_update_data(self) -> dict[str, dict[str, Any]]:
        try:
            return await self.api.get_doors()
        except AutoslideAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except AutoslideError as err:
            raise UpdateFailed(str(err)) from err

    async def async_listen(self) -> None:
        """Run the live connection."""
        try:
            await self.api.listen(self._on_message, self._on_connect)
        except AutoslideAuthError:
            self.config_entry.async_start_reauth(self.hass)

    @callback
    def _on_connect(self) -> None:
        # Something may have changed while disconnected.
        self.config_entry.async_create_task(self.hass, self.async_request_refresh())

    @callback
    def _on_message(self, message: dict[str, Any]) -> None:
        door_id = message.get("lockId")
        if door_id not in self.data:
            return
        door = dict(self.data[door_id])
        code = message.get("boltState")
        name = STATE_CODES.get(code)
        if name is None:
            _LOGGER.debug("Unrecognized door state %s", code)
            name = STATE_UNKNOWN
        command = message.get("command")
        status = command.get("status") if isinstance(command, dict) else None

        # As in the web app, an "unknown" without a command changes nothing.
        if name != STATE_UNKNOWN or status is not None:
            door["boltState"] = name
        # Some messages about cancelled commands come with an empty list.
        if message.get("deviceStates"):
            door["deviceStates"] = message["deviceStates"]
        if status == COMMAND_CANCELLED:
            self._clear_pending(door_id)
            reason = command.get("cancelReason")
            _LOGGER.warning(
                "%s did not carry out the command: %s",
                door.get("name"),
                CANCEL_REASONS.get(reason, f"reason {reason}"),
            )
        elif self.pending.get(door_id) == name:
            self._clear_pending(door_id)
        self.async_set_updated_data({**self.data, door_id: door})

    async def async_set_state(
        self, door_id: str, state_type: int, value: int, target: str | None = None
    ) -> None:
        """Change a device state; target is the lock state this leads to."""
        self._clear_pending(door_id)
        if target and self.data[door_id].get("boltState") != target:
            self.pending[door_id] = target

            async def _expired(_now: datetime) -> None:
                self._timers.pop(door_id, None)
                self.pending.pop(door_id, None)
                self.async_update_listeners()
                await self.async_request_refresh()

            self._timers[door_id] = async_call_later(
                self.hass, COMMAND_TIMEOUT, _expired
            )
            self.async_update_listeners()
        try:
            await self.api.update_state(door_id, state_type, value)
        except AutoslideError as err:
            self._clear_pending(door_id)
            self.async_update_listeners()
            raise HomeAssistantError(f"Autoslide: {err}") from err

    async def async_open(self, door_id: str) -> None:
        """Open the door once, by holding it open for a moment.

        The service accepts a direct open command, but the door ignores it.
        """
        mode = read_state(self.data[door_id], DEVICE_MODE)
        if mode == MODE_HOLD_OPEN:
            return
        await self.async_set_state(door_id, DEVICE_MODE, MODE_HOLD_OPEN)
        self.config_entry.async_create_background_task(
            self.hass,
            self._end_open(door_id, MODE_AUTO if mode is None else mode),
            "autoslide open once",
        )

    async def _end_open(self, door_id: str, mode: int) -> None:
        """Go back to the earlier mode, so the door is not left open."""
        for _ in range(30):
            if read_state(self.data[door_id], DEVICE_DOOR) == DOOR_OPEN:
                break
            await asyncio.sleep(0.5)
        await asyncio.sleep(OPEN_FOR)
        for attempt in range(3):
            try:
                await self.async_set_state(door_id, DEVICE_MODE, mode)
            except HomeAssistantError:
                await asyncio.sleep(3 * (attempt + 1))
                continue
            for _ in range(24):
                if read_state(self.data[door_id], DEVICE_MODE) == mode:
                    return
                await asyncio.sleep(0.5)
        _LOGGER.error("The door may still be held open. Check it in the Autoslide app")

    @callback
    def _clear_pending(self, door_id: str) -> None:
        self.pending.pop(door_id, None)
        if cancel := self._timers.pop(door_id, None):
            cancel()

    @callback
    def async_stop_timers(self) -> None:
        """Cancel every timer when the integration unloads."""
        for door_id in list(self._timers):
            self._clear_pending(door_id)
