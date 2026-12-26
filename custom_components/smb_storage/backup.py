"""Backup agent for SMB Storage."""

from collections.abc import AsyncIterator, Callable, Coroutine
from typing import Any, override

from homeassistant.components.backup import (
    AgentBackup,
    BackupAgent,
    BackupAgentError,
    OnProgressCallback,
)
from homeassistant.core import HomeAssistant, callback

from . import SMBStorageConfigEntry
from .const import DATA_BACKUP_AGENT_LISTENERS, DOMAIN


async def async_get_backup_agents(
    hass: HomeAssistant,
) -> list[BackupAgent]:
    """Register the backup agents."""
    entries: list[SMBStorageConfigEntry] = hass.config_entries.async_loaded_entries(
        DOMAIN
    )
    return [SMBBackupAgent(hass, entry) for entry in entries]


@callback
def async_register_backup_agents_listener(
    hass: HomeAssistant,
    *,
    listener: Callable[[], None],
    **kwargs: Any,
) -> Callable[[], None]:
    """Register a listener to be called when agents are added or removed."""
    hass.data.setdefault(DATA_BACKUP_AGENT_LISTENERS, []).append(listener)

    @callback
    def remove_listener() -> None:
        """Remove the listener."""
        hass.data[DATA_BACKUP_AGENT_LISTENERS].remove(listener)
        if not hass.data[DATA_BACKUP_AGENT_LISTENERS]:
            del hass.data[DATA_BACKUP_AGENT_LISTENERS]

    return remove_listener


class SMBBackupAgent(BackupAgent):
    """SMB Backup Storage agent."""

    domain = DOMAIN

    def __init__(self, hass: HomeAssistant, entry: SMBStorageConfigEntry) -> None:
        """Initialize the SMBBackupAgent backup sync agent."""
        super().__init__()
        self._entry: SMBStorageConfigEntry = entry
        self._hass: HomeAssistant = hass
        self.name: str = entry.title
        self.unique_id: str = entry.entry_id

    @override
    async def async_download_backup(
        self,
        backup_id: str,
        **kwargs: Any,
    ) -> AsyncIterator[bytes]:
        """Download a backup file from SMB."""
        raise BackupAgentError("Not implemented yet")

    @override
    async def async_upload_backup(
        self,
        *,
        open_stream: Callable[[], Coroutine[Any, Any, AsyncIterator[bytes]]],
        backup: AgentBackup,
        on_progress: OnProgressCallback,
        **kwargs: Any,
    ) -> None:
        """Upload a backup."""
        raise BackupAgentError("Not implemented yet")

    @override
    async def async_delete_backup(
        self,
        backup_id: str,
        **kwargs: Any,
    ) -> None:
        """Delete a backup file from SMB Storage."""
        raise BackupAgentError("Not implemented yet")

    @override
    async def async_list_backups(self, **kwargs: Any) -> list[AgentBackup]:
        """List backups stored on SMB Storage."""

        return []

    @override
    async def async_get_backup(
        self,
        backup_id: str,
        **kwargs: Any,
    ) -> AgentBackup:
        """Return a backup."""
        raise BackupAgentError("Not implemented yet")
