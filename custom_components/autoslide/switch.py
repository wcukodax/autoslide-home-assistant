"""Hold the door open, as a plain on/off switch for voice assistants."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import DEVICE_MODE, MODE_AUTO, MODE_HOLD_OPEN
from .coordinator import AutoslideConfigEntry
from .entity import AutoslideEntity, add_for_each_door

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AutoslideConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the switches."""
    add_for_each_door(entry, async_add_entities, AutoslideHoldOpen)


class AutoslideHoldOpen(AutoslideEntity, SwitchEntity):
    """On keeps the door open; off puts it back in Auto."""

    _attr_translation_key = "hold_open"
    _suffix = "_hold_open"

    @property
    def is_on(self) -> bool | None:
        """Return if the door is being held open."""
        mode = self.device_state(DEVICE_MODE)
        return None if mode is None else mode == MODE_HOLD_OPEN

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Open the door and keep it open."""
        await self.coordinator.async_set_state(
            self._door_id, DEVICE_MODE, MODE_HOLD_OPEN
        )

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Let the door close and work by itself again."""
        await self.coordinator.async_set_state(self._door_id, DEVICE_MODE, MODE_AUTO)
