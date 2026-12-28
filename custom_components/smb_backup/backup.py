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
from contextlib import contextmanager, suppress
from datetime import datetime
from functools import partial
from typing import Any, override

from homeassistant.components import persistent_notification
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
from homeassistant.helpers.translation import async_get_translations
from homeassistant.util import dt as dt_util
from homeassistant.util.async_iterator import (
    Abort,
    AsyncIteratorReader,
    AsyncIteratorWriter,
)

from . import SMBBackupConfigEntry
from .client import CannotConnect, InvalidAuth, Readable, SMBBackupError
from .const import DATA_BACKUP_AGENT_LISTENERS, DOMAIN, LOGGER, SIGNAL_HOST_REACHED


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


class ProgressReader:
    """Report the number of bytes read so far."""

    def __init__(
        self,
        source: Readable,
        loop: asyncio.AbstractEventLoop,
        on_progress: OnProgressCallback,
    ) -> None:
        """Wrap a source."""
        self._source = source
        self._loop = loop
        self._on_progress = on_progress
        self._total = 0

    def read(self, n: int = -1, /) -> bytes:
        """Read a block in the worker thread, report it in the event loop."""
        data = self._source.read(n)
        self._total += len(data)
        self._loop.call_soon_threadsafe(
            partial(self._on_progress, bytes_uploaded=self._total)
        )
        return data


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

    @override
    async def async_download_backup(
        self,
        backup_id: str,
        **kwargs: Any,
    ) -> AsyncIterator[bytes]:
        """Download a backup file from SMB."""
        data = self._entry.runtime_data
        with self._translate_errors():
            await data.waker.async_ensure_ready()
        name, _ = find_backup(await self._async_read_backups(), backup_id)
        LOGGER.debug("%s: Downloading %s.tar", self.name, name)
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
        name = re.sub(r'[<>:"/\\|?*]', "_", suggested_filename(backup)).removesuffix(
            ".tar"
        )
        metadata = json.dumps(backup.as_dict()).encode()

        with self._translate_errors():
            await data.waker.async_ensure_ready()
            LOGGER.debug(
                "%s: Uploading %s.tar (%d bytes)", self.name, name, backup.size
            )
            started = time.monotonic()
            reader = AsyncIteratorReader(self._hass.loop, await open_stream())
            source = ProgressReader(reader, self._hass.loop, on_progress)
            try:
                await self._hass.async_add_executor_job(
                    data.client.upload, f"{name}.tar", source
                )
            finally:
                reader.abort()

            # Otherwise a list that was read before could replace the new cache
            async with self._lock:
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
                LOGGER.debug(
                    "%s: Uploaded %s.tar in %.1f s",
                    self.name,
                    name,
                    time.monotonic() - started,
                )
                await data.cache.async_add(name, backup)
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
        if backup_id in data.deleting or (
            data.cache.backups is not None and not data.cache.exists(backup_id)
        ):
            raise BackupNotFound(f"Backup {backup_id} not found")

        with self._translate_errors():
            if data.cache.backups is None or not await data.waker.async_needs_wake():
                await self._async_delete_from_share(backup_id)
                return

        _, backup = find_backup(data.cache.backups, backup_id)
        data.deleting.add(backup_id)
        self._entry.async_create_background_task(
            self._hass,
            self._async_delete_and_notify(backup),
            "smb_backup delete",
        )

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

    async def _async_delete_from_share(self, backup_id: str) -> None:
        """Delete a backup from the share, wake the host if necessary."""
        data = self._entry.runtime_data
        with self._translate_errors():
            await data.waker.async_ensure_ready()
            name, _ = find_backup(await self._async_read_backups(), backup_id)
            async with self._lock:
                for extension in (".tar", ".json"):
                    await self._hass.async_add_executor_job(
                        data.client.delete, f"{name}{extension}"
                    )
                LOGGER.debug("%s: Deleted %s", self.name, name)
                await data.cache.async_discard(name)
            self._async_signal_host_reached()

    async def _async_delete_and_notify(self, backup: AgentBackup) -> None:
        """Delete a backup and notify the user, list it again on failure."""
        data = self._entry.runtime_data

        title = f"SMB Backup: {self.name}"
        pending_id = f"{DOMAIN}_{self._entry.entry_id}_delete_{backup.backup_id}"
        try:
            created = dt_util.parse_datetime(backup.date, raise_on_error=True)
            date = dt_util.as_local(created)

            persistent_notification.async_create(
                self._hass,
                await self._async_get_text(
                    "exceptions.delete_pending.message", name=backup.name, date=date
                ),
                title,
                pending_id,
            )

            try:
                await self._async_delete_from_share(backup.backup_id)
            except BackupNotFound:
                pass  # someone else deleted it in the meantime
            except BackupAgentError as exc:
                LOGGER.warning(
                    "%s: Could not delete %s: %s",
                    self.name,
                    backup.name,
                    exc,
                )

                persistent_notification.async_create(
                    self._hass,
                    await self._async_get_text(
                        "exceptions.delete_failed.message",
                        name=backup.name,
                        date=date,
                        reason=await self._async_get_text(
                            f"config.error.{exc.translation_key}"
                        ),
                    ),
                    title,
                )
        finally:
            data.deleting.discard(backup.backup_id)
            persistent_notification.async_dismiss(self._hass, pending_id)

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

        backups: dict[str, AgentBackup] = {}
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
        LOGGER.debug("%s: Found %d backups on the share", self.name, len(backups))
        await data.cache.async_update(backups)
        self._async_signal_host_reached()
        return backups

    async def _async_stream_file(self, name: str) -> AsyncGenerator[bytes]:
        """Yield the contents of a file while a worker thread reads it."""
        client = self._entry.runtime_data.client
        writer = AsyncIteratorWriter(self._hass.loop)

        def download() -> None:
            """Run in the worker thread, an empty block marks the end."""
            with suppress(Abort):
                try:
                    client.download(name, writer)
                finally:
                    writer.write(b"")

        started = time.monotonic()
        download_job = self._hass.async_add_executor_job(download)
        try:
            async for chunk in writer:
                yield chunk
            with self._translate_errors():
                await download_job
            LOGGER.debug(
                "%s: Downloaded %s in %.1f s",
                self.name,
                name,
                time.monotonic() - started,
            )
        finally:
            writer.abort()

    async def _async_known_backups(self) -> dict[str, AgentBackup]:
        """Return the cached backups at once and refresh them in the background."""
        cached = self._entry.runtime_data.cache.backups
        if cached is None:
            return await self._async_read_backups()

        if self._refresh_task is None or self._refresh_task.done():
            LOGGER.debug(
                "%s: Showing %d cached backups, refreshing in the background",
                self.name,
                len(cached),
            )
            self._refresh_task = self._entry.async_create_background_task(
                self._hass, self._async_refresh(), "smb_backup refresh"
            )

        cached = {
            name: backup
            for name, backup in cached.items()
            if backup.backup_id not in self._entry.runtime_data.deleting
        }
        return cached

    async def _async_refresh(self) -> None:
        """Update the cache, problems are only logged."""
        try:
            await self._async_read_backups()
        except BackupAgentError as exc:
            LOGGER.warning("%s: Could not update the backup list: %s", self.name, exc)

    async def _async_get_text(self, key: str, **placeholders: str | datetime) -> str:
        """Return a text in the language of Home Assistant."""

        texts = await async_get_translations(
            self._hass, self._hass.config.language, key.split(".")[0], {DOMAIN}
        )
        text = texts[f"component.{DOMAIN}.{key}"]
        return text.format(**placeholders)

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
