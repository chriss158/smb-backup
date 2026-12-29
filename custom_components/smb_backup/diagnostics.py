"""Diagnostics for SMB Backup."""

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_HOST, CONF_MAC, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant

from . import SMBBackupConfigEntry
from .client import SMBBackupClient, SMBBackupError

TO_REDACT = {
    CONF_HOST,
    CONF_MAC,
    CONF_PASSWORD,
    CONF_USERNAME,
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: SMBBackupConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    data = entry.runtime_data
    return {
        "config": async_redact_data(entry.data, TO_REDACT),
        "connection": await _async_test_connection(hass, data.client),
        "cached_backups": None
        if data.cache.backups is None
        else [
            {"backup_id": b.backup_id, "date": b.date, "size": b.size}
            for b in data.cache.backups.values()
        ],
        "pending_deletions": len(data.pending_deletions),
    }


async def _async_test_connection(hass: HomeAssistant, client: SMBBackupClient) -> str:
    """Return "ok" or the kind of error, the details could contain the host."""
    try:
        await hass.async_add_executor_job(client.check)
    except SMBBackupError as exc:
        return exc.translation_key
    return "ok"
