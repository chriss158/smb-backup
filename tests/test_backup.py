"""Tests for the backup agent."""

import asyncio
import io
import json
import os
import threading
from collections.abc import AsyncGenerator, AsyncIterator, Generator
from dataclasses import replace
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest
import smbclient
from homeassistant.components.backup import (
    AgentBackup,
    BackupAgent,
    BackupAgentError,
    BackupNotFound,
    async_get_manager,
)
from homeassistant.components.persistent_notification import (
    Notification,
    UpdateType,
    async_register_callback,
)
from homeassistant.const import (
    CONF_HOST,
    CONF_MAC,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_USERNAME,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.setup import async_setup_component

from custom_components.smb_backup.backup import async_register_backup_agents_listener
from custom_components.smb_backup.client import (
    CHUNK_SIZE,
    AccessDenied,
    CannotConnect,
    InvalidAuth,
    PathNotFound,
    SMBBackupClient,
    SMBBackupError,
    Writable,
)
from custom_components.smb_backup.const import (
    CONF_FOLDER,
    CONF_SHARE,
    DATA_BACKUP_AGENT_LISTENERS,
    DOMAIN,
    SIGNAL_HOST_REACHED,
)
from custom_components.smb_backup.wol import HostWaker

from .common import BACKUP, ENTRY_DATA, read_files, setup_entry


@pytest.fixture(autouse=True)
async def setup_backup(hass: HomeAssistant) -> None:
    """Set up the backup integration of Home Assistant."""
    assert await async_setup_component(hass, "backup", {})
    await hass.async_block_till_done()


@pytest.fixture
async def live_folder(
    hass: HomeAssistant, live_folder: SMBBackupClient
) -> AsyncGenerator[SMBBackupClient]:
    """Finish refreshing the list before the folder is deleted."""
    yield live_folder
    await hass.async_block_till_done(wait_background_tasks=True)


def get_agents(hass: HomeAssistant) -> dict[str, str]:
    """Return ID and name of our agents, as known by the backup manager."""
    return {
        agent_id: agent.name
        for agent_id, agent in async_get_manager(hass).backup_agents.items()
        if agent.domain == DOMAIN
    }


async def setup_agent(
    hass: HomeAssistant, client: SMBBackupClient | None = None
) -> BackupAgent:
    """Set up an entry, optionally for a live client, and return its agent."""
    data = dict(ENTRY_DATA)
    if client:
        data = {
            CONF_HOST: client.host,
            CONF_USERNAME: client.username,
            CONF_PASSWORD: client.password,
            CONF_SHARE: client.share,
            CONF_FOLDER: client.folder,
            CONF_PORT: client.port,
        }
    entry = await setup_entry(hass, data)
    return async_get_manager(hass).backup_agents[f"{DOMAIN}.{entry.entry_id}"]


@pytest.fixture
def mock_check() -> Generator[MagicMock]:
    """Replace the connection check, by default the host is ready."""
    with patch.object(SMBBackupClient, "check") as check:
        yield check


@pytest.fixture
def mock_upload() -> Generator[MagicMock]:
    """Replace the upload of the client."""
    with patch.object(SMBBackupClient, "upload") as upload:
        yield upload


@pytest.fixture
def mock_delete() -> Generator[MagicMock]:
    """Replace the deletion of files."""
    with patch.object(SMBBackupClient, "delete") as delete:
        yield delete


def record_signals(
    hass: HomeAssistant, agent: BackupAgent, changes: MagicMock
) -> list[int]:
    """Return a list that receives the number of changed files with each signal."""
    signals: list[int] = []
    async_dispatcher_connect(
        hass,
        SIGNAL_HOST_REACHED.format(agent.unique_id),
        callback(lambda: signals.append(changes.call_count)),
    )
    return signals


def live_folder_names(client: SMBBackupClient) -> list[str]:
    """Return all names in the folder, including partial files."""
    with client._connect() as options:
        return list(smbclient.listdir(client._root, **options))


async def stream(*chunks: bytes) -> AsyncIterator[bytes]:
    """Yield the chunks like Home Assistant does."""
    for chunk in chunks:
        yield chunk


async def test_agent_appears_and_disappears(hass: HomeAssistant) -> None:
    """The manager is notified when an entry is loaded or unloaded."""
    assert get_agents(hass) == {}

    entry = await setup_entry(hass, ENTRY_DATA, title="My storage")
    assert get_agents(hass) == {f"{DOMAIN}.{entry.entry_id}": "My storage"}

    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert get_agents(hass) == {}


async def test_every_entry_has_its_own_agent(hass: HomeAssistant) -> None:
    """Two entries are two separate backup locations."""
    await setup_entry(hass, ENTRY_DATA, title="First")
    await setup_entry(hass, {**ENTRY_DATA, CONF_FOLDER: "other"}, title="Second")

    assert sorted(get_agents(hass).values()) == ["First", "Second"]


async def test_listener_can_be_removed(hass: HomeAssistant) -> None:
    """A removed listener is not called anymore, others stay registered."""
    entry = await setup_entry(hass, ENTRY_DATA)
    before = list(hass.data[DATA_BACKUP_AGENT_LISTENERS])
    listener = MagicMock()
    remove = async_register_backup_agents_listener(hass, listener=listener)

    await hass.config_entries.async_unload(entry.entry_id)
    listener.assert_called()

    listener.reset_mock()
    remove()
    await hass.config_entries.async_setup(entry.entry_id)

    listener.assert_not_called()
    assert hass.data[DATA_BACKUP_AGENT_LISTENERS] == before


async def test_upload_writes_metadata_last(
    hass: HomeAssistant, mock_check: MagicMock, mock_upload: MagicMock
) -> None:
    """The archive comes first and the names are valid on SMB shares."""
    agent = await setup_agent(hass)

    await agent.async_upload_backup(
        open_stream=AsyncMock(return_value=stream(b"data")),
        backup=BACKUP,
        on_progress=MagicMock(),
    )

    archive, metadata = [call.args[0] for call in mock_upload.call_args_list]
    assert archive.endswith(".tar")
    assert metadata == archive.removesuffix(".tar") + ".json"
    assert not set(archive) & set('<>:"/\\|?*')


async def test_upload_error_is_translated(
    hass: HomeAssistant, mock_check: MagicMock, mock_upload: MagicMock
) -> None:
    """The manager gets its own error type and no metadata is written."""
    agent = await setup_agent(hass)
    mock_upload.side_effect = AccessDenied("No write access")

    with pytest.raises(BackupAgentError, match="No access"):
        await agent.async_upload_backup(
            open_stream=AsyncMock(return_value=stream(b"data")),
            backup=BACKUP,
            on_progress=MagicMock(),
        )

    mock_upload.assert_called_once()


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (CannotConnect("Details"), "Host not reachable: Details"),
        (InvalidAuth("Details"), "Wrong username or password"),
        (PathNotFound("Details"), "Share, folder, or file not found"),
        (AccessDenied("Details"), "No access to the share or folder"),
        (SMBBackupError("Details"), "Unexpected error: Details"),
    ],
)
async def test_errors_have_readable_messages(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    error: SMBBackupError,
    message: str,
) -> None:
    """The user sees a clear message, the details are always in the log."""
    agent = await setup_agent(hass)

    with (
        patch.object(SMBBackupClient, "read_metadata", side_effect=error),
        pytest.raises(BackupAgentError) as exc_info,
    ):
        await agent.async_list_backups()

    assert str(exc_info.value) == message
    assert f"{type(error).__name__} to Home Assistant: Details" in caplog.text


@pytest.mark.parametrize(
    ("error", "flows"),
    [
        (InvalidAuth, ["reauth_confirm"]),
        (AccessDenied, []),
        (CannotConnect, []),
    ],
)
async def test_only_rejected_login_asks_for_new_credentials(
    hass: HomeAssistant, error: type[SMBBackupError], flows: list[str]
) -> None:
    """Home Assistant asks once, no matter how often the login is rejected."""
    agent = await setup_agent(hass)

    with patch.object(SMBBackupClient, "read_metadata", side_effect=error):
        for _ in range(2):
            with pytest.raises(BackupAgentError):
                await agent.async_list_backups()
    await hass.async_block_till_done()

    in_progress = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [flow["step_id"] for flow in in_progress] == flows


@pytest.mark.parametrize("delete_error", [None, CannotConnect("Still offline")])
async def test_failed_metadata_removes_archive(
    hass: HomeAssistant,
    mock_check: MagicMock,
    mock_upload: MagicMock,
    caplog: pytest.LogCaptureFixture,
    delete_error: Exception | None,
) -> None:
    """No orphaned archive is left, a failed cleanup does not hide the cause."""
    agent = await setup_agent(hass)
    mock_upload.side_effect = [None, CannotConnect("Connection lost")]

    with (
        patch.object(SMBBackupClient, "delete", side_effect=delete_error) as delete,
        pytest.raises(BackupAgentError, match="Connection lost"),
    ):
        await agent.async_upload_backup(
            open_stream=AsyncMock(return_value=stream(b"data")),
            backup=BACKUP,
            on_progress=MagicMock(),
        )

    delete.assert_called_once_with(mock_upload.call_args_list[0].args[0])
    assert ("delete it manually" in caplog.text) is (delete_error is not None)


async def test_upload_without_host(
    hass: HomeAssistant, mock_check: MagicMock, mock_upload: MagicMock
) -> None:
    """The stream is not opened if the host is off and cannot be woken."""
    agent = await setup_agent(hass)
    mock_check.side_effect = CannotConnect("Host is off")
    open_stream = AsyncMock()

    with pytest.raises(BackupAgentError):
        await agent.async_upload_backup(
            open_stream=open_stream, backup=BACKUP, on_progress=MagicMock()
        )

    open_stream.assert_not_called()
    mock_upload.assert_not_called()


async def test_live_upload(hass: HomeAssistant, live_folder: SMBBackupClient) -> None:
    """Archive and metadata arrive unchanged and the progress is a running total."""
    agent = await setup_agent(hass, live_folder)
    chunks = [os.urandom(CHUNK_SIZE) for _ in range(3)]
    on_progress = MagicMock()

    await agent.async_upload_backup(
        open_stream=AsyncMock(return_value=stream(*chunks)),
        backup=BACKUP,
        on_progress=on_progress,
    )

    files = await hass.async_add_executor_job(read_files, live_folder)
    assert len(files) == 2
    archive = next(name for name in files if name.endswith(".tar"))
    metadata = files[archive.removesuffix(".tar") + ".json"]
    assert files[archive] == b"".join(chunks)
    assert AgentBackup.from_dict(json.loads(metadata)) == BACKUP

    totals = [call.kwargs["bytes_uploaded"] for call in on_progress.call_args_list]
    assert totals == sorted(totals)
    assert totals[0] == CHUNK_SIZE
    assert totals[-1] == BACKUP.size


async def test_list_never_wakes_the_host(hass: HomeAssistant) -> None:
    """Listing fails if the host is off, it is not woken."""
    agent = await setup_agent(hass)

    with (
        patch.object(
            SMBBackupClient, "read_metadata", side_effect=CannotConnect("Host is off")
        ),
        patch.object(HostWaker, "async_ensure_ready") as ensure_ready,
    ):
        with pytest.raises(BackupAgentError, match="Host is off"):
            await agent.async_list_backups()
        with pytest.raises(BackupAgentError, match="Host is off"):
            await agent.async_get_backup(BACKUP.backup_id)

    ensure_ready.assert_not_called()


async def test_cached_list_while_the_host_is_off(hass: HomeAssistant) -> None:
    """The last known backups are shown, the host is not woken."""
    agent = await setup_agent(hass)
    files = {"Some_file_name": json.dumps(BACKUP.as_dict()).encode()}

    with (
        patch.object(SMBBackupClient, "read_metadata", return_value=files) as read,
        patch.object(HostWaker, "async_ensure_ready") as ensure_ready,
    ):
        assert await agent.async_list_backups() == [BACKUP]
        await hass.async_block_till_done(wait_background_tasks=True)

        read.side_effect = CannotConnect("Off")
        for _ in range(2):
            assert await agent.async_list_backups() == [BACKUP]
            assert await agent.async_get_backup(BACKUP.backup_id) == BACKUP
            await hass.async_block_till_done(wait_background_tasks=True)

    ensure_ready.assert_not_called()


async def test_first_list_is_read_once(hass: HomeAssistant) -> None:
    """The list was just read, so it is not refreshed right away."""
    agent = await setup_agent(hass)

    with patch.object(SMBBackupClient, "read_metadata", return_value={}) as read:
        assert await agent.async_list_backups() == []
        await hass.async_block_till_done(wait_background_tasks=True)

    read.assert_called_once()


async def test_cached_list_does_not_wait_for_the_host(hass: HomeAssistant) -> None:
    """The cached list is returned at once, the new one is used the next time."""
    agent = await setup_agent(hass)
    files = {"Some_file_name": json.dumps(BACKUP.as_dict()).encode()}
    answer = threading.Event()
    started = []

    # A mock would run in the event loop, only a real function runs in a thread
    def read_metadata(client: SMBBackupClient) -> dict[str, bytes]:
        """Answer once the test allows it."""
        started.append(client)
        answer.wait(5)
        return files

    with patch.object(SMBBackupClient, "read_metadata", return_value={}):
        assert await agent.async_list_backups() == []
        await hass.async_block_till_done(wait_background_tasks=True)

    with patch.object(SMBBackupClient, "read_metadata", read_metadata):
        for _ in range(3):
            assert await agent.async_list_backups() == []
        assert not answer.is_set()

        answer.set()
        await hass.async_block_till_done(wait_background_tasks=True)
        assert len(started) == 1

        assert await agent.async_list_backups() == [BACKUP]
        await hass.async_block_till_done(wait_background_tasks=True)


async def test_refresh_during_upload_keeps_the_new_backup(
    hass: HomeAssistant, mock_check: MagicMock, mock_upload: MagicMock
) -> None:
    """A list that was read before the upload finished does not replace it."""
    agent = await setup_agent(hass)
    started = threading.Event()
    answer = threading.Event()

    def read_metadata(client: SMBBackupClient) -> dict[str, bytes]:
        """Return the old list once the test allows it."""
        started.set()
        answer.wait(5)
        return {}

    with patch.object(SMBBackupClient, "read_metadata", return_value={}):
        assert await agent.async_list_backups() == []

    with patch.object(SMBBackupClient, "read_metadata", read_metadata):
        assert await agent.async_list_backups() == []
        await hass.async_add_executor_job(started.wait, 5)
        upload = hass.async_create_task(
            agent.async_upload_backup(
                open_stream=AsyncMock(return_value=stream(b"data")),
                backup=BACKUP,
                on_progress=MagicMock(),
            )
        )
        await asyncio.wait([upload], timeout=0.2)
        answer.set()
        await upload
        await hass.async_block_till_done(wait_background_tasks=True)

    with patch.object(
        SMBBackupClient, "read_metadata", side_effect=CannotConnect("Off")
    ):
        assert await agent.async_list_backups() == [BACKUP]
        await hass.async_block_till_done(wait_background_tasks=True)


async def test_failed_refresh_is_logged(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """The cached list stays available and the problem is logged."""
    agent = await setup_agent(hass)

    with patch.object(SMBBackupClient, "read_metadata", return_value={}) as read:
        assert await agent.async_list_backups() == []
        await hass.async_block_till_done(wait_background_tasks=True)

        read.side_effect = AccessDenied("No read access")
        assert await agent.async_list_backups() == []
        await hass.async_block_till_done(wait_background_tasks=True)

    assert "Could not update the backup list: No access" in caplog.text


async def test_live_cache_follows_upload_and_delete(
    hass: HomeAssistant, live_folder: SMBBackupClient
) -> None:
    """The cached list is up to date even if the host is turned off right away."""
    agent = await setup_agent(hass, live_folder)
    offline = patch.object(
        SMBBackupClient, "read_metadata", side_effect=CannotConnect("Off")
    )
    assert await agent.async_list_backups() == []

    await agent.async_upload_backup(
        open_stream=AsyncMock(return_value=stream(b"data")),
        backup=BACKUP,
        on_progress=MagicMock(),
    )
    with offline:
        assert await agent.async_list_backups() == [BACKUP]

    await agent.async_delete_backup(BACKUP.backup_id)
    with offline:
        assert await agent.async_list_backups() == []


async def test_upload_signals_that_the_host_was_reached(
    hass: HomeAssistant, mock_check: MagicMock, mock_upload: MagicMock
) -> None:
    """The signal is sent once both files are on the share."""
    agent = await setup_agent(hass)
    signals = record_signals(hass, agent, mock_upload)

    await agent.async_upload_backup(
        open_stream=AsyncMock(return_value=stream(b"data")),
        backup=BACKUP,
        on_progress=MagicMock(),
    )

    assert signals == [2]


async def test_deletion_signals_that_the_host_was_reached(
    hass: HomeAssistant, mock_check: MagicMock, mock_delete: MagicMock
) -> None:
    """The last signal is sent once both files are deleted."""
    agent = await setup_agent(hass)
    signals = record_signals(hass, agent, mock_delete)
    files = {"file": json.dumps(BACKUP.as_dict()).encode()}

    with patch.object(SMBBackupClient, "read_metadata", return_value=files):
        await agent.async_delete_backup(BACKUP.backup_id)

    assert signals[-1] == 2


async def test_list_signals_only_if_the_host_was_reached(hass: HomeAssistant) -> None:
    """The cached list does not count as contact with the host."""
    agent = await setup_agent(hass)

    with patch.object(SMBBackupClient, "read_metadata", return_value={}) as read:
        signals = record_signals(hass, agent, read)
        await agent.async_list_backups()
        assert signals == [1]

        read.side_effect = CannotConnect("Off")
        await agent.async_list_backups()
        await hass.async_block_till_done(wait_background_tasks=True)
        assert read.call_count == 2
        assert signals == [1]


async def test_get_backup(hass: HomeAssistant) -> None:
    """A backup is found by its ID, which differs from the file name."""
    agent = await setup_agent(hass)
    files = {"Some_file_name": json.dumps(BACKUP.as_dict()).encode()}

    with patch.object(SMBBackupClient, "read_metadata", return_value=files):
        assert await agent.async_get_backup(BACKUP.backup_id) == BACKUP
        with pytest.raises(BackupNotFound):
            await agent.async_get_backup("unknown")


@pytest.mark.parametrize("content", [b"", b"\xff", b"[1]", b"{}"])
async def test_invalid_metadata_is_ignored(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture, content: bytes
) -> None:
    """A damaged file does not hide the other backups."""
    agent = await setup_agent(hass)
    files = {"damaged": content, "valid": json.dumps(BACKUP.as_dict()).encode()}

    with patch.object(SMBBackupClient, "read_metadata", return_value=files):
        assert await agent.async_list_backups() == [BACKUP]

    assert "Ignoring invalid metadata file damaged.json" in caplog.text


async def test_live_uploaded_backup_is_listed(
    hass: HomeAssistant, live_folder: SMBBackupClient
) -> None:
    """A backup is listed after the upload."""
    agent = await setup_agent(hass, live_folder)
    assert await agent.async_list_backups() == []

    await agent.async_upload_backup(
        open_stream=AsyncMock(return_value=stream(b"data")),
        backup=BACKUP,
        on_progress=MagicMock(),
    )

    assert await agent.async_list_backups() == [BACKUP]


async def test_delete_wakes_the_host_first(hass: HomeAssistant) -> None:
    """The host is woken before the backup is searched, the archive goes first."""
    agent = await setup_agent(hass)
    files = {"Some_file_name": json.dumps(BACKUP.as_dict()).encode()}
    calls = MagicMock()
    calls.read_metadata.return_value = files

    with (
        patch.object(HostWaker, "async_ensure_ready", side_effect=calls.wake),
        patch.object(SMBBackupClient, "read_metadata", calls.read_metadata),
        patch.object(SMBBackupClient, "delete", calls.delete),
    ):
        await agent.async_delete_backup(BACKUP.backup_id)

    assert calls.mock_calls == [
        call.wake(),
        call.read_metadata(),
        call.delete("Some_file_name.tar"),
        call.delete("Some_file_name.json"),
    ]


async def test_delete_unknown_backup(
    hass: HomeAssistant, mock_check: MagicMock
) -> None:
    """Nothing is deleted if the ID is unknown."""
    agent = await setup_agent(hass)

    with (
        patch.object(SMBBackupClient, "read_metadata", return_value={}),
        patch.object(SMBBackupClient, "delete") as delete,
        pytest.raises(BackupNotFound),
    ):
        await agent.async_delete_backup("unknown")

    delete.assert_not_called()


async def test_delete_wakes_the_host_for_a_cached_backup(
    hass: HomeAssistant, mock_delete: MagicMock
) -> None:
    """The cached list does not replace waking the host."""
    agent = await setup_agent(hass)
    files = {"file": json.dumps(BACKUP.as_dict()).encode()}

    with (
        patch.object(SMBBackupClient, "read_metadata", return_value=files),
        patch.object(HostWaker, "async_ensure_ready") as wake,
    ):
        assert await agent.async_list_backups() == [BACKUP]
        wake.assert_not_called()

        await agent.async_delete_backup(BACKUP.backup_id)

    wake.assert_awaited_once()
    assert mock_delete.call_count == 2


async def test_delete_does_not_wake_the_host_for_other_locations(
    hass: HomeAssistant,
) -> None:
    """Home Assistant asks all locations to delete a backup, even without a copy."""
    agent = await setup_agent(hass)
    files = {"file": json.dumps(BACKUP.as_dict()).encode()}
    with patch.object(SMBBackupClient, "read_metadata", return_value=files):
        assert await agent.async_list_backups() == [BACKUP]

    with (
        patch.object(HostWaker, "async_ensure_ready") as wake,
        pytest.raises(BackupNotFound),
    ):
        await agent.async_delete_backup("only-in-another-location")

    wake.assert_not_called()


@pytest.fixture
async def sleeping_agent(
    hass: HomeAssistant, mock_check: MagicMock
) -> AsyncGenerator[BackupAgent]:
    """Return an agent that knows one backup and can wake its host."""
    entry = await setup_entry(hass, {**ENTRY_DATA, CONF_MAC: "aa:bb:cc:dd:ee:ff"})
    agent = async_get_manager(hass).backup_agents[f"{DOMAIN}.{entry.entry_id}"]
    files = {"file": json.dumps(BACKUP.as_dict()).encode()}

    with patch.object(SMBBackupClient, "read_metadata", return_value=files):
        assert await agent.async_list_backups() == [BACKUP]
        mock_check.side_effect = CannotConnect("Off")
        yield agent


@pytest.mark.parametrize(
    ("error", "deleted_files", "remaining"),
    [
        (None, 2, []),
        (CannotConnect("Not ready in time"), 0, [BACKUP]),
    ],
)
async def test_delete_continues_in_the_background(
    hass: HomeAssistant,
    sleeping_agent: BackupAgent,
    mock_delete: MagicMock,
    caplog: pytest.LogCaptureFixture,
    error: Exception | None,
    deleted_files: int,
    remaining: list[AgentBackup],
) -> None:
    """The backup disappears at once and only comes back if deleting it failed."""
    awake = asyncio.Event()

    async def wake() -> None:
        """Wait until the test wakes the host."""
        await awake.wait()
        if error:
            raise error

    with patch.object(HostWaker, "async_ensure_ready", side_effect=wake):
        async with asyncio.timeout(1):
            await sleeping_agent.async_delete_backup(BACKUP.backup_id)
        assert "Host is off, deleting file in the background" in caplog.text
        assert await sleeping_agent.async_list_backups() == []
        assert "Showing 0 cached backups" in caplog.text
        with pytest.raises(BackupNotFound):
            await sleeping_agent.async_get_backup(BACKUP.backup_id)
        with pytest.raises(BackupNotFound):
            await sleeping_agent.async_delete_backup(BACKUP.backup_id)
        mock_delete.assert_not_called()

        awake.set()
        await hass.async_block_till_done(wait_background_tasks=True)

    assert mock_delete.call_count == deleted_files
    cache = sleeping_agent._entry.runtime_data.cache
    assert list(cache.backups.values()) == remaining
    assert ("Could not delete" in caplog.text) is bool(error)
    assert (": Deleting file" in caplog.text) is not bool(error)
    assert (": Deleted file" in caplog.text) is not bool(error)


async def test_backup_that_is_already_deleted_is_not_a_failure(
    hass: HomeAssistant,
    sleeping_agent: BackupAgent,
    mock_delete: MagicMock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Someone else may delete the files while the host is woken."""
    with (
        patch.object(HostWaker, "async_ensure_ready"),
        patch.object(SMBBackupClient, "read_metadata", return_value={}),
    ):
        await sleeping_agent.async_delete_backup(BACKUP.backup_id)
        await hass.async_block_till_done(wait_background_tasks=True)

    assert f"{BACKUP.name} was already deleted" in caplog.text
    assert "Could not delete" not in caplog.text
    mock_delete.assert_not_called()


async def test_backup_comes_back_if_the_host_is_lost_after_waking(
    hass: HomeAssistant, sleeping_agent: BackupAgent, caplog: pytest.LogCaptureFixture
) -> None:
    """A host that disappears again does not count as a successful deletion."""
    error = CannotConnect("Lost")
    with (
        patch.object(HostWaker, "async_ensure_ready"),
        patch.object(SMBBackupClient, "read_metadata", side_effect=error),
        patch.object(SMBBackupClient, "delete", side_effect=error),
    ):
        await sleeping_agent.async_delete_backup(BACKUP.backup_id)
        await hass.async_block_till_done(wait_background_tasks=True)

    assert "Could not delete" in caplog.text
    assert await sleeping_agent.async_list_backups() == [BACKUP]


async def test_backup_comes_back_after_reloading(
    hass: HomeAssistant, sleeping_agent: BackupAgent, mock_delete: MagicMock
) -> None:
    """A deletion that is interrupted by a reload does not hide the backup."""
    entry = sleeping_agent._entry
    with patch.object(
        HostWaker, "async_ensure_ready", side_effect=asyncio.Event().wait
    ):
        await sleeping_agent.async_delete_backup(BACKUP.backup_id)
        assert await hass.config_entries.async_reload(entry.entry_id)

    agent = async_get_manager(hass).backup_agents[f"{DOMAIN}.{entry.entry_id}"]
    assert await agent.async_list_backups() == [BACKUP]
    mock_delete.assert_not_called()


async def test_backup_comes_back_after_an_unexpected_error(
    sleeping_agent: BackupAgent,
) -> None:
    """Metadata with an invalid date does not hide the backup forever."""
    backup = replace(BACKUP, date="invalid")
    data = sleeping_agent._entry.runtime_data
    await data.cache.async_update({"file": backup})
    data.deleting.add(backup.backup_id)
    assert await sleeping_agent.async_list_backups() == []

    with pytest.raises(ValueError):
        await sleeping_agent._async_delete_and_notify(backup)

    (visible,) = await sleeping_agent.async_list_backups()
    assert visible.backup_id == backup.backup_id


async def test_waiting_deletions_stay_hidden_after_a_refresh(
    hass: HomeAssistant, sleeping_agent: BackupAgent
) -> None:
    """Reading the share again does not show a backup that is about to be deleted."""
    with patch.object(
        HostWaker, "async_ensure_ready", side_effect=asyncio.Event().wait
    ):
        await sleeping_agent.async_delete_backup(BACKUP.backup_id)
        await sleeping_agent._async_read_backups()
        assert await sleeping_agent.async_list_backups() == []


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


# The time zone of the tests is US/Pacific
EN_BACKUP = f"The backup “{BACKUP.name}” from 2026-12-26 18:00"
DE_BACKUP = f"Das Backup „{BACKUP.name}“ vom 26.12.2026 um 18:00 Uhr"
EN_PENDING = f"The host was woken up. {EN_BACKUP} will be deleted automatically"
DE_PENDING = f"Der Host wurde geweckt. {DE_BACKUP} wird automatisch gelöscht"


@pytest.mark.parametrize(
    ("language", "error", "during", "after"),
    [
        ("en", None, EN_PENDING, []),
        ("de", None, DE_PENDING, []),
        (
            "en",
            CannotConnect("Not ready in time"),
            EN_PENDING,
            [
                (
                    f"{EN_BACKUP} could not be deleted. "
                    "Host not reachable. Make sure it is running."
                )
            ],
        ),
        (
            "en",
            InvalidAuth("Logon failure"),
            EN_PENDING,
            [f"{EN_BACKUP} could not be deleted. Wrong username or password."],
        ),
        (
            "de",
            CannotConnect("Not ready in time"),
            DE_PENDING,
            [
                (
                    f"{DE_BACKUP} konnte nicht gelöscht werden. "
                    "Host nicht erreichbar. Prüfe, ob er läuft."
                )
            ],
        ),
    ],
)
async def test_delete_in_the_background_shows_a_notification(
    hass: HomeAssistant,
    sleeping_agent: BackupAgent,
    mock_delete: MagicMock,
    notifications: dict[str, Notification],
    language: str,
    error: Exception | None,
    during: str,
    after: list[str],
) -> None:
    """The notification disappears, unless the backup could not be deleted."""
    hass.config.language = language
    woken = asyncio.Event()
    awake = asyncio.Event()

    async def wake() -> None:
        """Wait until the test wakes the host."""
        woken.set()
        await awake.wait()
        if error:
            raise error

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


async def test_each_deleted_backup_has_its_own_notification(
    hass: HomeAssistant,
    sleeping_agent: BackupAgent,
    mock_delete: MagicMock,
    notifications: dict[str, Notification],
) -> None:
    """Deleting a second backup does not replace the notification of the first."""
    (entry,) = hass.config_entries.async_entries(DOMAIN)
    second = replace(BACKUP, backup_id="def456", name="Second")
    await entry.runtime_data.cache.async_add("second", second)
    awake = asyncio.Event()

    with patch.object(HostWaker, "async_ensure_ready", side_effect=awake.wait):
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


async def test_delete_waits_if_the_host_is_running(
    sleeping_agent: BackupAgent, mock_check: MagicMock, mock_delete: MagicMock
) -> None:
    """Errors are reported to Home Assistant if the host does not need to be woken."""
    mock_check.side_effect = None
    mock_delete.side_effect = AccessDenied("Read-only")

    with pytest.raises(BackupAgentError, match="No access"):
        await sleeping_agent.async_delete_backup(BACKUP.backup_id)


async def test_failed_delete_keeps_metadata(
    hass: HomeAssistant, mock_check: MagicMock
) -> None:
    """The backup stays listed if its archive cannot be deleted."""
    agent = await setup_agent(hass)
    files = {"Some_file_name": json.dumps(BACKUP.as_dict()).encode()}

    with (
        patch.object(SMBBackupClient, "read_metadata", return_value=files),
        patch.object(
            SMBBackupClient, "delete", side_effect=AccessDenied("No write access")
        ) as delete,
        pytest.raises(BackupAgentError, match="No access"),
    ):
        await agent.async_delete_backup(BACKUP.backup_id)

    delete.assert_called_once_with("Some_file_name.tar")


async def test_live_concurrent_deletes(
    hass: HomeAssistant, live_folder: SMBBackupClient
) -> None:
    """Deleting and listing at the same time do not disturb each other."""
    agent = await setup_agent(hass, live_folder)
    backups = [replace(BACKUP, backup_id=f"id{index}") for index in range(6)]
    for backup in backups:
        metadata = json.dumps(backup.as_dict()).encode()
        for extension, content in ((".tar", b"data"), (".json", metadata)):
            await hass.async_add_executor_job(
                live_folder.upload,
                f"{backup.backup_id}{extension}",
                io.BytesIO(content),
            )

    async with asyncio.timeout(10):
        await asyncio.gather(
            *(agent.async_delete_backup(backup.backup_id) for backup in backups[1:]),
            *(agent.async_list_backups() for _ in range(5)),
        )

    names = await hass.async_add_executor_job(live_folder_names, live_folder)
    assert sorted(names) == ["id0.json", "id0.tar"]


async def test_download_wakes_the_host(hass: HomeAssistant) -> None:
    """The host is woken before the backup is searched."""
    agent = await setup_agent(hass)
    calls = MagicMock()
    calls.read_metadata.return_value = {}

    with (
        patch.object(HostWaker, "async_ensure_ready", side_effect=calls.wake),
        patch.object(SMBBackupClient, "read_metadata", calls.read_metadata),
        pytest.raises(BackupNotFound),
    ):
        await agent.async_download_backup("unknown")

    assert calls.mock_calls == [call.wake(), call.read_metadata()]


async def test_interrupted_download_is_reported(
    hass: HomeAssistant, mock_check: MagicMock
) -> None:
    """A truncated download must not look like a complete one."""
    agent = await setup_agent(hass)
    files = {"Some_file_name": json.dumps(BACKUP.as_dict()).encode()}

    def download(name: str, target: Writable) -> None:
        """Write the first part, then lose the connection."""
        assert name == "Some_file_name.tar"
        target.write(b"first part")
        raise CannotConnect("Connection lost")

    received = []
    with (
        patch.object(SMBBackupClient, "read_metadata", return_value=files),
        patch.object(SMBBackupClient, "download", side_effect=download),
    ):
        async with asyncio.timeout(10):
            with pytest.raises(BackupAgentError, match="Connection lost"):
                async for chunk in await agent.async_download_backup(BACKUP.backup_id):
                    received.append(chunk)

    assert received == [b"first part"]


@pytest.mark.parametrize("size", [0, 10, CHUNK_SIZE * 3 + 1])
async def test_live_download(
    hass: HomeAssistant, live_folder: SMBBackupClient, size: int
) -> None:
    """The downloaded backup is identical and arrives in blocks."""
    agent = await setup_agent(hass, live_folder)
    data = os.urandom(size)
    await agent.async_upload_backup(
        open_stream=AsyncMock(return_value=stream(data)),
        backup=BACKUP,
        on_progress=MagicMock(),
    )

    async with asyncio.timeout(10):
        download = await agent.async_download_backup(BACKUP.backup_id)
        chunks = [chunk async for chunk in download]

    assert b"".join(chunks) == data
    assert all(len(chunk) <= CHUNK_SIZE for chunk in chunks)


async def test_live_aborted_download(
    hass: HomeAssistant, live_folder: SMBBackupClient
) -> None:
    """The worker thread ends and releases the file if nobody reads anymore."""
    agent = await setup_agent(hass, live_folder)
    await agent.async_upload_backup(
        open_stream=AsyncMock(return_value=stream(b"x" * CHUNK_SIZE * 8)),
        backup=BACKUP,
        on_progress=MagicMock(),
    )

    download = await agent.async_download_backup(BACKUP.backup_id)
    assert isinstance(download, AsyncGenerator)
    async with asyncio.timeout(10):
        await anext(download)
        await download.aclose()
        await hass.async_block_till_done()
        await agent.async_delete_backup(BACKUP.backup_id)

    assert await agent.async_list_backups() == []


async def test_live_cancelled_upload(
    hass: HomeAssistant, live_folder: SMBBackupClient
) -> None:
    """Cancelling during the transfer leaves no file behind."""
    agent = await setup_agent(hass, live_folder)
    waiting = asyncio.Event()

    async def endless_stream() -> AsyncIterator[bytes]:
        """Yield some data, then wait forever."""
        yield b"x" * CHUNK_SIZE * 2
        waiting.set()
        await asyncio.Event().wait()

    task = hass.async_create_task(
        agent.async_upload_backup(
            open_stream=AsyncMock(return_value=endless_stream()),
            backup=BACKUP,
            on_progress=MagicMock(),
        )
    )
    async with asyncio.timeout(10):
        await waiting.wait()
        files = await hass.async_add_executor_job(live_folder_names, live_folder)
        assert [name.endswith(".tar.partial") for name in files] == [True]

        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        # The worker thread cleans up on its own after the task has ended
        while await hass.async_add_executor_job(live_folder_names, live_folder):
            await asyncio.sleep(0.05)
