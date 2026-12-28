"""Notifications about backups that are deleted in the background."""

from datetime import datetime

from homeassistant.components import persistent_notification
from homeassistant.components.backup import AgentBackup, BackupAgentError
from homeassistant.core import HomeAssistant, callback
from homeassistant.util import dt as dt_util

from . import SMBBackupConfigEntry
from .const import DOMAIN
from .texts import async_get_text


class DeleteNotification:
    """Tell the user what happens to a backup that is being deleted."""

    def __init__(
        self, hass: HomeAssistant, entry: SMBBackupConfigEntry, backup: AgentBackup
    ) -> None:
        """Prepare the notification, nothing is shown yet."""
        self._hass = hass
        self._backup = backup
        self._title = f"SMB Backup: {entry.title}"
        self._pending_id = f"{DOMAIN}_{entry.entry_id}_delete_{backup.backup_id}"

    async def async_show_pending(self) -> None:
        """Tell the user that the backup is deleted once the host is awake."""

        persistent_notification.async_create(
            self._hass,
            await async_get_text(
                self._hass,
                "exceptions.delete_pending.message",
                name=self._backup.name,
                date=self._date,
            ),
            self._title,
            self._pending_id,
        )

    async def async_show_failed(self, error: BackupAgentError) -> None:
        """Tell the user why the backup could not be deleted."""

        persistent_notification.async_create(
            self._hass,
            await async_get_text(
                self._hass,
                "exceptions.delete_failed.message",
                name=self._backup.name,
                date=self._date,
                reason=await async_get_text(
                    self._hass, f"config.error.{error.translation_key}"
                ),
            ),
            self._title,
        )

    @callback
    def async_dismiss_pending(self) -> None:
        """Remove the first notification, a failure stays visible."""

        persistent_notification.async_dismiss(self._hass, self._pending_id)

    @property
    def _date(self) -> datetime:
        """Return the date of the backup in local time."""
        created = dt_util.parse_datetime(self._backup.date, raise_on_error=True)
        return dt_util.as_local(created)
