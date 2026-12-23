"""Autoslide doors as locks."""

from __future__ import annotations

from typing import Any

from homeassistant.components.lock import LockEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import (
    DEVICE_MODE,
    MODE_AUTO,
    MODE_SECURE,
    STATE_JAMMED,
    STATE_LOCKED,
    STATE_LOCKED_JAMMED,
    STATE_UNLOCKED,
    STATE_UNLOCKED_JAMMED,
)
from .coordinator import AutoslideConfigEntry
from .entity import AutoslideEntity, add_for_each_door

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AutoslideConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the locks."""
    add_for_each_door(entry, async_add_entities, AutoslideLock)


class AutoslideLock(AutoslideEntity, LockEntity):
    """Lock means Secure mode; unlock means Auto mode, as in the Autoslide app."""

    _attr_name = None

    @property
    def is_locked(self) -> bool | None:
        """Return if locked; None when the service does not know."""
        state = self.door.get("boltState")
        if state in (STATE_LOCKED, STATE_LOCKED_JAMMED):
            return True
        if state in (STATE_UNLOCKED, STATE_UNLOCKED_JAMMED):
            return False
        return None

    @property
    def is_jammed(self) -> bool:
        """Return if the lock is jammed."""
        return self.door.get("boltState") in (
            STATE_JAMMED,
            STATE_LOCKED_JAMMED,
            STATE_UNLOCKED_JAMMED,
        )

    @property
    def is_locking(self) -> bool:
        """Return if the door is on its way to locked."""
        return self.coordinator.pending.get(self._door_id) == STATE_LOCKED

    @property
    def is_unlocking(self) -> bool:
        """Return if the door is on its way to unlocked."""
        return self.coordinator.pending.get(self._door_id) == STATE_UNLOCKED

    async def async_lock(self, **kwargs: Any) -> None:
        """Lock the door."""
        await self.coordinator.async_set_state(
            self._door_id, DEVICE_MODE, MODE_SECURE, STATE_LOCKED
        )

    async def async_unlock(self, **kwargs: Any) -> None:
        """Unlock the door and let its sensors open it."""
        await self.coordinator.async_set_state(
            self._door_id, DEVICE_MODE, MODE_AUTO, STATE_UNLOCKED
        )
