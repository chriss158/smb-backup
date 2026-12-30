"""Notifications about waking the host."""

from enum import StrEnum

from homeassistant.components import persistent_notification
from homeassistant.core import HomeAssistant, callback

from . import SMBBackupConfigEntry
from .client import SMBBackupError
from .const import DOMAIN
from .texts import async_get_text


class WakeState(StrEnum):
    """States of waking the host that the user is told about."""

    PENDING = "pending"
    FAILED = "failed"


class WakeAction(StrEnum):
    """Actions that need the host to be awake."""

    UPLOAD = "upload"
    DOWNLOAD = "download"
    DELETE = "delete"


class WakeNotification:
    """Tell the user that the host is being woken up for an action."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: SMBBackupConfigEntry,
        action: WakeAction,
    ) -> None:
        """Prepare the notification, nothing is shown yet."""
        self._hass = hass
        self._entry = entry
        self._action = action
        # Each action has its own ID, so it does not replace the failure of another one
        self._id = f"{DOMAIN}_{entry.entry_id}_{action}"
        self._pending_shown = False

    async def async_show_pending(self) -> None:
        """Show a pending notification."""
        self._pending_shown = True
        await self._async_create(WakeState.PENDING)

    async def async_show_failed(self, error: SMBBackupError) -> None:
        """Show a failed notification with the given error."""
        if not self._pending_shown:
            return
        await self._async_create(
            WakeState.FAILED,
            reason=await async_get_text(
                self._hass, f"config.error.{error.translation_key}"
            ),
        )

    @callback
    def async_dismiss_pending(self) -> None:
        """Remove the pending notification."""
        if not self._pending_shown:
            return
        self._pending_shown = False
        self._async_dismiss(WakeState.PENDING)

    @callback
    def async_dismiss_failed(self) -> None:
        """Remove the failed notification."""
        self._async_dismiss(WakeState.FAILED)

    def _async_dismiss(self, state: WakeState) -> None:
        """Dismiss the notification with the given state."""
        persistent_notification.async_dismiss(self._hass, f"{self._id}_{state}")

    async def _async_create(self, state: WakeState, **placeholders: str) -> None:
        """Create a notification with the given state and placeholders."""
        persistent_notification.async_create(
            self._hass,
            await async_get_text(
                self._hass,
                f"exceptions.wake_{state}_{self._action}.message",
                **placeholders,
            ),
            f"SMB Backup: {self._entry.title}",
            f"{self._id}_{state}",
        )
