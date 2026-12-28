"""Last known list of backups, available while the host is off."""

from typing import Any

from homeassistant.components.backup import AgentBackup
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DOMAIN, LOGGER

STORAGE_VERSION = 1


class BackupCache:
    """Keep the last known backups of one config entry on disk."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        """Initialize the cache, nothing is known until it is loaded."""
        self._store: Store[dict[str, dict[str, Any]]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{entry_id}"
        )
        self.backups: dict[str, AgentBackup] | None = None

    async def async_load(self) -> None:
        """Load the backups from disk, an unreadable list counts as unknown."""
        data = await self._store.async_load()
        if data is None:
            return
        try:
            self.backups = {
                name: AgentBackup.from_dict(item) for name, item in data.items()
            }
        except (ValueError, KeyError, TypeError) as exc:
            LOGGER.warning(
                "Ignoring the invalid backup list in %s: %r", self._store.key, exc
            )

    async def async_update(self, backups: dict[str, AgentBackup]) -> None:
        """Replace the known backups, write to disk only if they changed."""
        if backups == self.backups:
            return
        self.backups = backups
        await self._store.async_save(
            {name: backup.as_dict() for name, backup in backups.items()}
        )

    async def async_remove(self) -> None:
        """Delete the file."""
        await self._store.async_remove()

    async def async_add(self, name: str, backup: AgentBackup) -> None:
        """Add an uploaded backup, unless the list is still unknown."""
        if self.backups is not None:
            await self.async_update({**self.backups, name: backup})

    async def async_discard(self, name: str) -> None:
        """Forget a deleted backup, unless the list is still unknown."""
        if self.backups is not None:
            await self.async_update(
                {n: b for n, b in self.backups.items() if n != name}
            )

    def exists(self, backup_id: str) -> bool:
        """Return True if the backup is in the last known list."""
        return self.backups is not None and any(
            backup.backup_id == backup_id for backup in self.backups.values()
        )
