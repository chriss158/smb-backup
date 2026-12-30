"""Tests for the notifications about waking the host."""

import asyncio
import json
from collections.abc import Awaitable, Callable, Generator
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components.backup import BackupAgent, BackupAgentError
from homeassistant.components.persistent_notification import (
    Notification,
    UpdateType,
    async_register_callback,
)
from homeassistant.core import HomeAssistant, callback

from custom_components import smb_backup
from custom_components.smb_backup.client import (
    CannotConnect,
    InvalidAuth,
    SMBBackupClient,
)
from custom_components.smb_backup.const import DOMAIN
from custom_components.smb_backup.wol import HostWaker

from .common import BACKUP

MAC = "aa:bb:cc:dd:ee:ff"


def load_messages(language: str) -> tuple[str, str]:
    """Return the translated messages, so that tests do not depend on the wording."""
    folder = Path(smb_backup.__file__).parent / "translations"
    texts = json.loads((folder / f"{language}.json").read_text("utf-8"))
    pending: str = texts["exceptions"]["wake_pending"]["message"]
    failed: str = texts["exceptions"]["wake_failed"]["message"]
    return pending, failed.format(reason=texts["config"]["error"]["cannot_connect"])


EN_PENDING, EN_FAILED = load_messages("en")
DE_PENDING, DE_FAILED = load_messages("de")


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


@pytest.fixture
def mock_transfer() -> Generator[None]:
    """Replace the transfer of files."""
    with (
        patch.object(SMBBackupClient, "upload"),
        patch.object(SMBBackupClient, "download"),
    ):
        yield


async def download(agent: BackupAgent) -> None:
    """Download the backup completely."""
    async for _ in await agent.async_download_backup(BACKUP.backup_id):
        pass


async def upload(agent: BackupAgent) -> None:
    """Upload a backup, the content does not matter."""
    await agent.async_upload_backup(
        open_stream=AsyncMock(), backup=BACKUP, on_progress=MagicMock()
    )


async def delete(agent: BackupAgent) -> None:
    """Delete the backup, this continues in the background if the host is off."""
    await agent.async_delete_backup(BACKUP.backup_id)


@pytest.mark.usefixtures("mock_transfer", "mock_delete")
@pytest.mark.parametrize("action", [download, upload, delete])
@pytest.mark.parametrize(
    ("language", "message"),
    [pytest.param("en", EN_PENDING, id="en"), pytest.param("de", DE_PENDING, id="de")],
)
async def test_notification_is_shown_while_the_host_is_woken(
    hass: HomeAssistant,
    sleeping_agent: BackupAgent,
    notifications: dict[str, Notification],
    action: Callable[[BackupAgent], Awaitable[None]],
    language: str,
    message: str,
) -> None:
    """The user knows that it takes a while, whatever the host is needed for."""
    hass.config.language = language
    during: list[Notification] = []

    async def wake(mac: str, reason: str) -> None:
        """Remember what is shown while the host is starting."""
        during.extend(notifications.values())

    with patch.object(HostWaker, "_async_wake", side_effect=wake):
        await action(sleeping_agent)
        await hass.async_block_till_done(wait_background_tasks=True)

    (shown,) = during
    assert shown["title"] == "SMB Backup: Test storage"
    assert shown["message"] == message
    assert notifications == {}


@pytest.mark.parametrize("transfer", [download, upload])
@pytest.mark.parametrize(
    ("language", "message"),
    [pytest.param("en", EN_FAILED, id="en"), pytest.param("de", DE_FAILED, id="de")],
)
async def test_failure_is_shown_if_the_host_does_not_wake_up(
    hass: HomeAssistant,
    sleeping_agent: BackupAgent,
    notifications: dict[str, Notification],
    transfer: Callable[[BackupAgent], Awaitable[None]],
    language: str,
    message: str,
) -> None:
    """Only the reason stays visible, Home Assistant gets the error as well."""
    hass.config.language = language

    with (
        patch.object(HostWaker, "_async_wake", side_effect=CannotConnect("Off")),
        pytest.raises(BackupAgentError),
    ):
        await transfer(sleeping_agent)

    assert [item["message"] for item in notifications.values()] == [message]


@pytest.mark.parametrize(
    ("wake_error", "delete_error", "after"),
    [
        pytest.param(CannotConnect("Off"), None, [EN_FAILED], id="host-stays-off"),
        pytest.param(None, CannotConnect("Lost"), [], id="lost-after-waking"),
    ],
)
async def test_failure_in_the_background_is_only_shown_for_waking(
    hass: HomeAssistant,
    sleeping_agent: BackupAgent,
    notifications: dict[str, Notification],
    mock_delete: MagicMock,
    wake_error: Exception | None,
    delete_error: Exception | None,
    after: list[str],
) -> None:
    """Later errors are logged, and the backup is visible again."""
    mock_delete.side_effect = delete_error

    with patch.object(HostWaker, "_async_wake", side_effect=wake_error):
        await delete(sleeping_agent)
        await hass.async_block_till_done(wait_background_tasks=True)

    assert [item["message"] for item in notifications.values()] == after


@pytest.mark.usefixtures("mock_delete")
@pytest.mark.parametrize(
    ("error", "after"),
    [
        pytest.param(None, [], id="deleted"),
        pytest.param(CannotConnect("Off"), [EN_FAILED], id="failed"),
    ],
)
async def test_several_actions_share_one_notification(
    hass: HomeAssistant,
    sleeping_agent: BackupAgent,
    notifications: dict[str, Notification],
    error: Exception | None,
    after: list[str],
) -> None:
    """Deleting many backups does not flood the user with notifications."""
    second = replace(BACKUP, backup_id="def456", name="Second")
    files = {
        "first": json.dumps(BACKUP.as_dict()).encode(),
        "second": json.dumps(second.as_dict()).encode(),
    }
    woken = asyncio.Event()
    awake = asyncio.Event()
    finish = AsyncMock(side_effect=error)

    async def wake(mac: str, reason: str) -> None:
        """Wait until the test wakes the host."""
        woken.set()
        await awake.wait()
        await finish()

    with (
        patch.object(SMBBackupClient, "read_metadata", return_value=files),
        patch.object(HostWaker, "_async_wake", side_effect=wake),
    ):
        await sleeping_agent.async_list_backups()
        await hass.async_block_till_done(wait_background_tasks=True)

        await sleeping_agent.async_delete_backup(BACKUP.backup_id)
        await sleeping_agent.async_delete_backup(second.backup_id)
        async with asyncio.timeout(5):
            await woken.wait()
        assert [item["message"] for item in notifications.values()] == [EN_PENDING]

        awake.set()
        await hass.async_block_till_done(wait_background_tasks=True)

    assert [item["message"] for item in notifications.values()] == after


@pytest.mark.usefixtures("mock_transfer")
async def test_old_failure_disappears_with_the_next_action(
    sleeping_agent: BackupAgent,
    notifications: dict[str, Notification],
    mock_check: MagicMock,
) -> None:
    """The host may have been turned on by hand in the meantime."""
    with (
        patch.object(HostWaker, "_async_wake", side_effect=CannotConnect("Off")),
        pytest.raises(BackupAgentError),
    ):
        await upload(sleeping_agent)
    assert [item["message"] for item in notifications.values()] == [EN_FAILED]

    mock_check.side_effect = None
    await upload(sleeping_agent)

    assert notifications == {}


async def test_cancelled_action_keeps_the_notification_of_another_one(
    hass: HomeAssistant,
    sleeping_agent: BackupAgent,
    notifications: dict[str, Notification],
) -> None:
    """The host is still being woken for the first action."""
    woken = asyncio.Event()

    async def wake(mac: str, reason: str) -> None:
        """Replace waking a host that never gets ready."""
        woken.set()
        await asyncio.Event().wait()

    with patch.object(HostWaker, "_async_wake", side_effect=wake):
        await delete(sleeping_agent)
        async with asyncio.timeout(5):
            await woken.wait()
        second = hass.async_create_task(upload(sleeping_agent))
        await asyncio.sleep(0)
        second.cancel()
        await asyncio.wait([second])

    assert [item["message"] for item in notifications.values()] == [EN_PENDING]


@pytest.mark.parametrize(
    ("mac", "error"),
    [
        pytest.param(None, CannotConnect("Off"), id="without-mac"),
        pytest.param(MAC, InvalidAuth("Rejected"), id="invalid-auth"),
    ],
)
async def test_no_notification_if_the_host_was_not_woken(
    hass: HomeAssistant,
    sleeping_agent: BackupAgent,
    notifications: dict[str, Notification],
    mock_check: MagicMock,
    mac: str | None,
    error: Exception,
) -> None:
    """Home Assistant already reports the error."""
    (entry,) = hass.config_entries.async_entries(DOMAIN)
    mock_check.side_effect = error

    with (
        patch.object(entry.runtime_data.waker, "_mac", mac),
        pytest.raises(BackupAgentError),
    ):
        await upload(sleeping_agent)

    assert notifications == {}


@pytest.mark.usefixtures("mock_transfer", "mock_delete")
@pytest.mark.parametrize("action", [download, upload, delete])
async def test_no_notification_if_the_host_is_running(
    hass: HomeAssistant,
    sleeping_agent: BackupAgent,
    mock_check: MagicMock,
    action: Callable[[BackupAgent], Awaitable[None]],
) -> None:
    """Nothing is shown, not even for a moment."""
    mock_check.side_effect = None
    changes = MagicMock()
    async_register_callback(hass, callback(changes))

    await action(sleeping_agent)

    changes.assert_not_called()
