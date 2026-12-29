"""Tests for the notifications about backups that are deleted in the background."""

import asyncio
import json
from dataclasses import replace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.components.backup import BackupAgent
from homeassistant.components.persistent_notification import (
    Notification,
    UpdateType,
    async_register_callback,
)
from homeassistant.core import HomeAssistant, callback

from custom_components.smb_backup.client import (
    CannotConnect,
    InvalidAuth,
    SMBBackupClient,
)
from custom_components.smb_backup.wol import HostWaker

from .common import BACKUP

# The time zone of the tests is US/Pacific
EN_BACKUP = f"The backup “{BACKUP.name}” from 2026-12-26 18:00"
DE_BACKUP = f"Das Backup „{BACKUP.name}“ vom 26.12.2026 um 18:00 Uhr"
EN_PENDING = f"The host was woken up. {EN_BACKUP} will be deleted automatically"
DE_PENDING = f"Der Host wurde geweckt. {DE_BACKUP} wird automatisch gelöscht"


@pytest.fixture
def notifications(hass: HomeAssistant) -> dict[str, Notification]:
    """Return the notifications that are shown at the moment."""
    shown: dict[str, Notification] = {}

    @callback
    def update(change: UpdateType, changed: dict[str, Notification]) -> None:
        """Keep track of the notifications."""
        if change is UpdateType.REMOVED:
            for notification_id in changed:
                del shown[notification_id]
        else:
            shown.update(changed)

    async_register_callback(hass, update)
    return shown


@pytest.mark.usefixtures("mock_delete")
@pytest.mark.parametrize(
    ("language", "error", "during", "after"),
    [
        pytest.param("en", None, EN_PENDING, [], id="en-deleted"),
        pytest.param("de", None, DE_PENDING, [], id="de-deleted"),
        pytest.param(
            "en",
            CannotConnect("Not ready in time"),
            EN_PENDING,
            [
                (
                    f"{EN_BACKUP} could not be deleted. "
                    "Host not reachable. Make sure it is running."
                )
            ],
            id="en-not-reachable",
        ),
        pytest.param(
            "en",
            InvalidAuth("Logon failure"),
            EN_PENDING,
            [f"{EN_BACKUP} could not be deleted. Wrong username or password."],
            id="en-invalid-auth",
        ),
        pytest.param(
            "de",
            CannotConnect("Not ready in time"),
            DE_PENDING,
            [
                (
                    f"{DE_BACKUP} konnte nicht gelöscht werden. "
                    "Host nicht erreichbar. Prüfe, ob er läuft."
                )
            ],
            id="de-not-reachable",
        ),
    ],
)
async def test_notification_is_shown_until_the_backup_is_deleted(
    hass: HomeAssistant,
    sleeping_agent: BackupAgent,
    notifications: dict[str, Notification],
    language: str,
    error: Exception | None,
    during: str,
    after: list[str],
) -> None:
    """The notification disappears, a failure is reported with its reason."""
    hass.config.language = language
    woken = asyncio.Event()
    awake = asyncio.Event()
    finish = AsyncMock(side_effect=error)

    async def wake() -> None:
        """Wait until the test wakes the host."""
        woken.set()
        await awake.wait()
        await finish()

    with patch.object(HostWaker, "async_ensure_ready", side_effect=wake):
        await sleeping_agent.async_delete_backup(BACKUP.backup_id)
        async with asyncio.timeout(5):
            await woken.wait()
        (pending,) = notifications.values()
        assert pending["title"] == "SMB Backup: Test storage"
        assert pending["message"].startswith(during)

        awake.set()
        await hass.async_block_till_done(wait_background_tasks=True)

    assert [item["message"] for item in notifications.values()] == after


@pytest.mark.usefixtures("mock_delete")
async def test_each_deleted_backup_has_its_own_notification(
    hass: HomeAssistant,
    sleeping_agent: BackupAgent,
    notifications: dict[str, Notification],
) -> None:
    """Deleting a second backup does not replace the notification of the first."""
    second = replace(BACKUP, backup_id="def456", name="Second")
    files = {
        "first": json.dumps(BACKUP.as_dict()).encode(),
        "second": json.dumps(second.as_dict()).encode(),
    }
    awake = asyncio.Event()

    with (
        patch.object(SMBBackupClient, "read_metadata", return_value=files),
        patch.object(HostWaker, "async_ensure_ready", side_effect=awake.wait),
    ):
        await sleeping_agent.async_list_backups()
        await hass.async_block_till_done(wait_background_tasks=True)

        await sleeping_agent.async_delete_backup(BACKUP.backup_id)
        await sleeping_agent.async_delete_backup(second.backup_id)
        await hass.async_block_till_done()
        first_message, second_message = (
            item["message"] for item in notifications.values()
        )
        assert BACKUP.name in first_message
        assert second.name in second_message

        awake.set()
        await hass.async_block_till_done(wait_background_tasks=True)

    assert notifications == {}
