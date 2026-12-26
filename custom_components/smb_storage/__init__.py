"""Integration for SMB Storage."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    CONF_HOST,
    CONF_MAC,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_USERNAME,
)
from homeassistant.core import HomeAssistant

from .client import SMBStorageClient
from .const import CONF_FOLDER, CONF_SHARE, DATA_BACKUP_AGENT_LISTENERS, DOMAIN, LOGGER
from .wol import HostWaker


@dataclass
class SMBStorageData:
    """Objects shared by all parts of the integration."""

    client: SMBStorageClient
    waker: HostWaker


type SMBStorageConfigEntry = ConfigEntry[SMBStorageData]


def create_client(data: Mapping[str, Any]) -> SMBStorageClient:
    """Create a client from the data entered by the user."""
    return SMBStorageClient(
        host=data[CONF_HOST],
        username=data[CONF_USERNAME],
        password=data[CONF_PASSWORD],
        share=data[CONF_SHARE],
        folder=data[CONF_FOLDER],
        port=data[CONF_PORT],
    )


async def async_setup_entry(hass: HomeAssistant, entry: SMBStorageConfigEntry) -> bool:
    """Set up SMB Storage from a config entry, the server may be off."""
    client = create_client(entry.data)

    async def async_check() -> None:
        """Run the blocking check in a thread."""
        await hass.async_add_executor_job(client.check)

    entry.runtime_data = SMBStorageData(
        client=client,
        waker=HostWaker(async_check, entry.data.get(CONF_MAC)),
    )

    def async_notify_backup_listeners() -> None:
        for listener in hass.data.get(DATA_BACKUP_AGENT_LISTENERS, []):
            listener()

    entry.async_on_unload(entry.async_on_state_change(async_notify_backup_listeners))

    return True


async def async_unload_entry(hass: HomeAssistant, entry: SMBStorageConfigEntry) -> bool:
    """Unload SMB Storage config entry."""

    LOGGER.debug(
        "Unloading %s integration for %s",
        DOMAIN,
        entry.title,
    )
    return True
