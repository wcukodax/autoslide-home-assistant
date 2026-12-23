"""Open and close the door once, without changing its mode."""

from __future__ import annotations

from typing import Any

from homeassistant.components.cover import (
    CoverDeviceClass,
    CoverEntity,
    CoverEntityFeature,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import (
    DEVICE_DOOR,
    DEVICE_MODE,
    DOOR_CLOSE,
    DOOR_CLOSED,
    MODE_AUTO,
    MODE_HOLD_OPEN,
)
from .coordinator import AutoslideConfigEntry
from .entity import AutoslideEntity, add_for_each_door

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AutoslideConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the doors."""
    add_for_each_door(entry, async_add_entities, AutoslideDoor)


class AutoslideDoor(AutoslideEntity, CoverEntity):
    """The sliding door itself."""

    _attr_translation_key = "door"
    _attr_device_class = CoverDeviceClass.DOOR
    _attr_supported_features = CoverEntityFeature.OPEN | CoverEntityFeature.CLOSE
    _suffix = "_door"

    @property
    def is_closed(self) -> bool | None:
        """Return if the door is shut."""
        state = self.device_state(DEVICE_DOOR)
        return None if state is None else state == DOOR_CLOSED

    @property
    def is_closing(self) -> bool:
        """Return if the door was told to close and has not reported shut yet."""
        return self.device_state(DEVICE_DOOR) == DOOR_CLOSE

    async def async_open_cover(self, **kwargs: Any) -> None:
        """Open the door. In Auto mode it closes again by itself."""
        await self.coordinator.async_open(self._door_id)

    async def async_close_cover(self, **kwargs: Any) -> None:
        """Close the door. A door that is held open goes back to Auto to close."""
        if self.device_state(DEVICE_MODE) == MODE_HOLD_OPEN:
            await self.coordinator.async_set_state(
                self._door_id, DEVICE_MODE, MODE_AUTO
            )
            return
        await self.coordinator.async_set_state(self._door_id, DEVICE_DOOR, DOOR_CLOSE)
