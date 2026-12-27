"""Diagnostics for SMB Storage."""

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_HOST, CONF_MAC, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant

from . import SMBStorageConfigEntry

TO_REDACT = {
    CONF_HOST,
    CONF_MAC,
    CONF_PASSWORD,
    CONF_USERNAME,
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: SMBStorageConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    data = entry.runtime_data
    return {
        "config": async_redact_data(entry.data, TO_REDACT),
        "cached_backups": len(data.cache.backups)
        if data.cache.backups is not None
        else None,
        "woken_by_us": data.waker.woken_by_us,
    }
