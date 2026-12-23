"""The door's mode, as on its own Mode button."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import DEVICE_MODE, MODE_AUTO, MODE_HOLD_OPEN, MODE_PET, MODE_SECURE
from .coordinator import AutoslideConfigEntry
from .entity import AutoslideEntity, add_for_each_door

PARALLEL_UPDATES = 1

MODES = {
    "auto": MODE_AUTO,
    "hold_open": MODE_HOLD_OPEN,
    "pet": MODE_PET,
    "secure": MODE_SECURE,
}
NAMES = {value: name for name, value in MODES.items()}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AutoslideConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the mode pickers."""
    add_for_each_door(entry, async_add_entities, AutoslideMode)


class AutoslideMode(AutoslideEntity, SelectEntity):
    """Pick a door mode."""

    _attr_translation_key = "mode"
    _suffix = "_mode"

    @property
    def options(self) -> list[str]:
        """Return the modes the door has."""
        return list(MODES)

    @property
    def current_option(self) -> str | None:
        """Return the mode the door is in."""
        return NAMES.get(self.device_state(DEVICE_MODE))

    async def async_select_option(self, option: str) -> None:
        """Change the mode."""
        await self.coordinator.async_set_state(
            self._door_id, DEVICE_MODE, MODES[option]
        )
