"""Integration for SMB Backup."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    CONF_BROADCAST_ADDRESS,
    CONF_HOST,
    CONF_MAC,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_USERNAME,
    Platform,
)
from homeassistant.core import HomeAssistant

from .cache import BackupCache
from .client import SMBBackupClient
from .const import (
    CONF_FOLDER,
    CONF_SHARE,
    DATA_BACKUP_AGENT_LISTENERS,
    DOMAIN,
    LOGGER,
)
from .wol import DEFAULT_BROADCAST_ADDRESS, HostWaker


@dataclass
class SMBBackupData:
    """Objects shared by all parts of the integration."""

    client: SMBBackupClient
    waker: HostWaker
    cache: BackupCache
    # IDs of backups that are hidden until they are deleted in the background
    pending_deletions: set[str] = field(default_factory=set)


type SMBBackupConfigEntry = ConfigEntry[SMBBackupData]

PLATFORMS = [Platform.SENSOR]


def create_client(data: Mapping[str, Any]) -> SMBBackupClient:
    """Create a client from the data entered by the user."""
    return SMBBackupClient(
        host=data[CONF_HOST],
        username=data[CONF_USERNAME],
        password=data[CONF_PASSWORD],
        share=data[CONF_SHARE],
        folder=data[CONF_FOLDER],
        port=data[CONF_PORT],
    )


async def async_setup_entry(hass: HomeAssistant, entry: SMBBackupConfigEntry) -> bool:
    """Set up SMB Backup from a config entry, the host may be off."""
    client = create_client(entry.data)
    cache = BackupCache(hass, entry.entry_id)
    await cache.async_load()

    async def async_check() -> None:
        """Run the blocking check in a thread."""
        await hass.async_add_executor_job(client.check)

    entry.runtime_data = SMBBackupData(
        client=client,
        waker=HostWaker(
            entry.title,
            async_check,
            entry.data.get(CONF_MAC),
            entry.data.get(CONF_BROADCAST_ADDRESS, DEFAULT_BROADCAST_ADDRESS),
        ),
        cache=cache,
    )

    def async_notify_backup_listeners() -> None:
        for listener in hass.data.get(DATA_BACKUP_AGENT_LISTENERS, []):
            listener()

    entry.async_on_unload(entry.async_on_state_change(async_notify_backup_listeners))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    LOGGER.debug(
        "Set up %s, Wake-on-LAN is %s, %s cached backups",
        entry.title,
        "enabled" if entry.data.get(CONF_MAC) else "disabled",
        "no" if cache.backups is None else len(cache.backups),
    )

    return True


async def async_unload_entry(hass: HomeAssistant, entry: SMBBackupConfigEntry) -> bool:
    """Unload SMB Backup config entry."""

    LOGGER.debug(
        "Unloading %s integration for %s",
        DOMAIN,
        entry.title,
    )
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    return unload_ok


async def async_remove_entry(hass: HomeAssistant, entry: SMBBackupConfigEntry) -> None:
    """Delete the cached list, the backups on the share are kept."""
    await BackupCache(hass, entry.entry_id).async_remove()
