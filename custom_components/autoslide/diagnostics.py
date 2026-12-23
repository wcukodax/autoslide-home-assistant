"""Downloadable troubleshooting file, with private details removed."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .coordinator import AutoslideConfigEntry

TO_REDACT = {
    "id", "lockId", "userId", "deviceId", "permissionId", "username", "email",
    "firstName", "lastName", "phoneNumber", "name", "description", "address",
    "latitude", "longitude", "serialNumber", "macAddress", "lastAccessedUser",
    "permissions", "performer", "receiver", "recipient", "sender", "title",
    "refresh_token", "sessionId", "gatewayId", "hmac", "userName", "device_id", "unique_id", "token", "key", "secret",
}  # fmt: skip


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: AutoslideConfigEntry
) -> dict[str, Any]:
    """Return what the service reported, for working out door modes."""
    coordinator = entry.runtime_data
    return async_redact_data(
        {
            "live_connection": coordinator.api.connected,
            "last_update_success": coordinator.last_update_success,
            "doors": list(coordinator.data.values()),
            "recent_messages": list(coordinator.api.recent_messages),
        },
        TO_REDACT,
    )
