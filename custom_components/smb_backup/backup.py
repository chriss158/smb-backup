"""Backup agent for SMB Backup."""

import asyncio
import io
import json
import re
import time
from collections.abc import (
    AsyncGenerator,
    AsyncIterator,
    Callable,
    Coroutine,
    Generator,
)
from contextlib import aclosing, contextmanager
from functools import partial
from typing import Any, override

from homeassistant.components.backup import (
    AgentBackup,
    BackupAgent,
    BackupAgentError,
    BackupNotFound,
    OnProgressCallback,
    suggested_filename,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.util.async_iterator import (
    AsyncIteratorReader,
)

from . import SMBBackupConfigEntry
from .client import CannotConnect, InvalidAuth, SMBBackupError
from .const import DATA_BACKUP_AGENT_LISTENERS, DOMAIN, LOGGER, SIGNAL_HOST_REACHED
from .notifications import WakeAction, WakeNotification
from .streams import ProgressReader, async_stream_from_thread


async def async_get_backup_agents(
    hass: HomeAssistant,
) -> list[BackupAgent]:
    """Register the backup agents."""
    entries: list[SMBBackupConfigEntry] = hass.config_entries.async_loaded_entries(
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


def find_backup(
    backups: dict[str, AgentBackup], backup_id: str
) -> tuple[str, AgentBackup]:
    """Return file name without extension and metadata of a backup."""
    for name, backup in backups.items():
        if backup_id == backup.backup_id:
            return name, backup
    raise BackupNotFound(f"Backup {backup_id} not found")


def get_file_name(backup: AgentBackup) -> str:
    """Return a file name without extension that is allowed on SMB shares."""
    return re.sub(r'[<>:"/\\|?*]', "_", suggested_filename(backup)).removesuffix(".tar")


class SMBBackupAgent(BackupAgent):
    """Backup location in one folder on an SMB share."""

    domain = DOMAIN

    def __init__(self, hass: HomeAssistant, entry: SMBBackupConfigEntry) -> None:
        """Initialize the SMBBackupAgent backup sync agent."""
        super().__init__()
        self._entry: SMBBackupConfigEntry = entry
        self._hass: HomeAssistant = hass
        self.name: str = entry.title
        self.unique_id: str = entry.entry_id
        self._lock = asyncio.Lock()
        self._refresh_task: asyncio.Task[None] | None = None

    # region Called by Home Assistant

    @override
    async def async_download_backup(
        self,
        backup_id: str,
        **kwargs: Any,
    ) -> AsyncIterator[bytes]:
        """Download a backup file from SMB."""
        with self._translate_errors():
            await self._async_wake_and_notify(WakeAction.DOWNLOAD)
            name, _ = find_backup(await self._async_read_backups(), backup_id)
        return self._async_stream_file(f"{name}.tar")

    @override
    async def async_upload_backup(
        self,
        *,
        open_stream: Callable[[], Coroutine[Any, Any, AsyncIterator[bytes]]],
        backup: AgentBackup,
        on_progress: OnProgressCallback,
        **kwargs: Any,
    ) -> None:
        """Upload a backup, the metadata is written last."""
        data = self._entry.runtime_data
        name = get_file_name(backup)

        with self._translate_errors():
            await self._async_wake_and_notify(WakeAction.UPLOAD)
            LOGGER.debug(
                "%s: Uploading %s.tar (%d bytes)", self.name, name, backup.size
            )

            started = time.monotonic()
            await self._async_upload_archive(name, await open_stream(), on_progress)

            # Otherwise a list that was read before could replace the new cache
            async with self._lock:
                await self._async_upload_metadata(name, backup)

                LOGGER.debug(
                    "%s: Uploaded %s.tar in %.1f s",
                    self.name,
                    name,
                    time.monotonic() - started,
                )
                await data.cache.async_add(name, backup)

            if data.cache.backups is None:
                await self._async_refresh()
            self._async_signal_host_reached()

    @override
    async def async_delete_backup(
        self,
        backup_id: str,
        **kwargs: Any,
    ) -> None:
        """Delete a backup from the share."""
        data = self._entry.runtime_data
        # Home Assistant asks all locations and skips those that raise BackupNotFound.
        # Check this first, so the host is not woken up without a reason.
        if backup_id in data.pending_deletions or (
            data.cache.backups is not None and not data.cache.exists(backup_id)
        ):
            raise BackupNotFound(f"Backup {backup_id} not found")

        with self._translate_errors():
            if data.cache.backups is None or not await data.waker.async_needs_wake():
                await self._async_delete_from_share(backup_id)
                return

        name, backup = find_backup(data.cache.backups, backup_id)

        LOGGER.debug("%s: Host is off, deleting %s in the background", self.name, name)
        self._async_delete_in_background(backup)

    @override
    async def async_list_backups(self, **kwargs: Any) -> list[AgentBackup]:
        """List backups stored on the share."""

        backups = await self._async_known_backups()
        return list(backups.values())

    @override
    async def async_get_backup(
        self,
        backup_id: str,
        **kwargs: Any,
    ) -> AgentBackup:
        """Return a backup."""
        _, backup = find_backup(await self._async_known_backups(), backup_id)
        return backup

    # endregion

    # region List

    async def _async_known_backups(self) -> dict[str, AgentBackup]:
        """Return the cached backups at once and refresh them in the background."""
        cached = self._entry.runtime_data.cache.backups
        if cached is None:
            return await self._async_read_backups()

        visible = {
            name: backup
            for name, backup in cached.items()
            if backup.backup_id not in self._entry.runtime_data.pending_deletions
        }
        if self._refresh_task is None or self._refresh_task.done():
            LOGGER.debug(
                "%s: Showing %d cached backups, refreshing in the background",
                self.name,
                len(visible),
            )
            self._refresh_task = self._entry.async_create_background_task(
                self._hass, self._async_refresh(), "smb_backup refresh"
            )

        return visible

    async def _async_refresh(self) -> None:
        """Update the cache, problems are only logged."""
        try:
            await self._async_read_backups()
        except BackupAgentError as exc:
            LOGGER.warning("%s: Could not update the backup list: %s", self.name, exc)

    async def _async_read_backups(self) -> dict[str, AgentBackup]:
        """Return all backups by file name without extension, never wake the host."""
        data = self._entry.runtime_data

        with self._translate_errors():
            try:
                async with self._lock:
                    files = await self._hass.async_add_executor_job(
                        data.client.read_metadata
                    )
            except CannotConnect as exc:
                if data.cache.backups is None:
                    raise
                LOGGER.debug(
                    "%s: Host is not reachable, keeping %d cached backups: %s",
                    self.name,
                    len(data.cache.backups),
                    exc,
                )
                return data.cache.backups

        backups = self._parse_metadata(files)

        LOGGER.debug("%s: Found %d backups on the share", self.name, len(backups))
        await data.cache.async_update(backups)
        self._async_signal_host_reached()
        return backups

    def _parse_metadata(self, files: dict[str, bytes]) -> dict[str, AgentBackup]:
        """Return the backups described by the metadata files, skip invalid ones."""
        backups = {}
        for name, content in files.items():
            try:
                backups[name] = AgentBackup.from_dict(json.loads(content))
            except (ValueError, KeyError, TypeError) as exc:
                LOGGER.warning(
                    "%s: Ignoring invalid metadata file %s.json: %r",
                    self.name,
                    name,
                    exc,
                )
        return backups

    # endregion

    # region Download

    async def _async_stream_file(self, name: str) -> AsyncGenerator[bytes]:
        """Yield the contents of a file while a worker thread reads it."""

        download = partial(self._entry.runtime_data.client.download, name)
        LOGGER.debug("%s: Downloading %s", self.name, name)
        started = time.monotonic()
        with self._translate_errors():
            async with aclosing(async_stream_from_thread(self._hass, download)) as file:
                async for chunk in file:
                    yield chunk

        LOGGER.debug(
            "%s: Downloaded %s in %.1f s",
            self.name,
            name,
            time.monotonic() - started,
        )

    # endregion

    # region Upload

    async def _async_upload_archive(
        self, name: str, stream: AsyncIterator[bytes], on_progress: OnProgressCallback
    ) -> None:
        """Upload the backup itself while a worker thread reads the stream."""
        data = self._entry.runtime_data
        reader = AsyncIteratorReader(self._hass.loop, stream)
        source = ProgressReader(reader, self._hass.loop, on_progress)
        try:
            await self._hass.async_add_executor_job(
                data.client.upload, f"{name}.tar", source
            )
        finally:
            reader.abort()

    async def _async_upload_metadata(self, name: str, backup: AgentBackup) -> None:
        """Upload the metadata, remove the archive if this fails."""
        data = self._entry.runtime_data
        metadata = json.dumps(backup.as_dict()).encode()
        try:
            await self._hass.async_add_executor_job(
                data.client.upload, f"{name}.json", io.BytesIO(metadata)
            )
        except SMBBackupError:
            try:
                await self._hass.async_add_executor_job(
                    data.client.delete, f"{name}.tar"
                )
            except SMBBackupError as exc:
                LOGGER.warning(
                    "%s: Could not remove %s.tar after a failed upload, "
                    "delete it manually: %s",
                    self.name,
                    name,
                    exc,
                )
            raise

    # endregion

    # region Delete

    @callback
    def _async_delete_in_background(self, backup: AgentBackup) -> None:
        """Hide a backup and start deleting it, list it again on failure."""
        data = self._entry.runtime_data

        async def delete() -> None:
            """Home Assistant does not wait for this, so errors are only logged."""
            try:
                await self._async_delete_from_share(backup.backup_id)
            except BackupNotFound:
                LOGGER.debug("%s: %s was already deleted", self.name, backup.name)
            except BackupAgentError as exc:
                LOGGER.warning(
                    "%s: Could not delete %s: %s",
                    self.name,
                    backup.name,
                    exc,
                )
            finally:
                data.pending_deletions.discard(backup.backup_id)

        data.pending_deletions.add(backup.backup_id)
        self._entry.async_create_background_task(
            self._hass,
            delete(),
            "smb_backup delete",
        )

    async def _async_delete_from_share(self, backup_id: str) -> None:
        """Delete a backup from the share, wake the host if necessary."""
        data = self._entry.runtime_data

        with self._translate_errors():
            await self._async_wake_and_notify(WakeAction.DELETE)
            name, _ = find_backup(await self._async_read_backups(), backup_id)

        async with self._lock:
            LOGGER.debug("%s: Deleting %s", self.name, name)
            for extension in (".tar", ".json"):
                with self._translate_errors():
                    await self._hass.async_add_executor_job(
                        data.client.delete, f"{name}{extension}"
                    )
            LOGGER.debug("%s: Deleted %s", self.name, name)
            await data.cache.async_discard(name)
        self._async_signal_host_reached()

    # endregion

    # region Shared helpers

    async def _async_wake_and_notify(self, action: WakeAction) -> None:
        """Wake the host if necessary, show a notification until it is ready."""
        data = self._entry.runtime_data

        notification = WakeNotification(self._hass, self._entry, action)
        notification.async_dismiss_failed()
        try:
            await data.waker.async_ensure_ready(on_wake=notification.async_show_pending)
        except SMBBackupError as exc:
            await notification.async_show_failed(exc)
            raise
        finally:
            notification.async_dismiss_pending()

    @callback
    def _async_signal_host_reached(self) -> None:
        """Let the sensor update its value while the host is running."""
        async_dispatcher_send(
            self._hass, SIGNAL_HOST_REACHED.format(self._entry.entry_id)
        )

    @contextmanager
    def _translate_errors(self) -> Generator[None]:
        """Turn client errors into errors the backup manager understands."""
        try:
            yield
        except SMBBackupError as exc:
            LOGGER.debug(
                "%s: Reporting %s to Home Assistant: %s",
                self.name,
                type(exc).__name__,
                exc,
            )
            if isinstance(exc, InvalidAuth):
                self._entry.async_start_reauth(self._hass)
            raise BackupAgentError(
                translation_domain=DOMAIN,
                translation_key=exc.translation_key,
                translation_placeholders={"error": str(exc)},
            ) from exc

    # endregion
