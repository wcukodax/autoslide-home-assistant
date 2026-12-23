"""What all Autoslide entities share."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import read_state
from .const import DOMAIN, MANUFACTURER
from .coordinator import AutoslideConfigEntry, AutoslideCoordinator


class AutoslideEntity(CoordinatorEntity[AutoslideCoordinator]):
    """One part of one door."""

    _attr_has_entity_name = True
    _suffix = ""

    def __init__(self, coordinator: AutoslideCoordinator, door_id: str) -> None:
        super().__init__(coordinator)
        self._door_id = door_id
        self._attr_unique_id = f"{door_id}{self._suffix}"
        door = coordinator.data[door_id]
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, door_id)},
            manufacturer=MANUFACTURER,
            name=door.get("name") or "Autoslide door",
            sw_version=door.get("firmwareVersion"),
        )

    @property
    def available(self) -> bool:
        """Return if the door is still on the account and reachable."""
        return super().available and self._door_id in self.coordinator.data

    @property
    def door(self) -> dict[str, Any]:
        """Return the newest data for this door."""
        return self.coordinator.data[self._door_id]

    def device_state(self, state_type: int) -> int | None:
        """Return one of the door's numbered states."""
        return read_state(self.door, state_type)


@callback
def add_for_each_door(
    entry: AutoslideConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
    create: Callable[[AutoslideCoordinator, str], AutoslideEntity],
) -> None:
    """Add doors now, and any that show up on the account later."""
    coordinator = entry.runtime_data
    known: set[str] = set()

    @callback
    def add_new() -> None:
        new = set(coordinator.data) - known
        known.update(new)
        async_add_entities(create(coordinator, door_id) for door_id in new)

    add_new()
    entry.async_on_unload(coordinator.async_add_listener(add_new))
