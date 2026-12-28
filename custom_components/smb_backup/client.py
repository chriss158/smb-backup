"""Blocking SMB client, does not depend on Home Assistant."""

import errno
import logging
import shutil
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Protocol
from uuid import uuid4

import smbclient
from smbprotocol.connection import Connection
from smbprotocol.exceptions import (
    LogonFailure,
    SMBConnectionClosed,
    SMBException,
    SMBOSError,
)
from smbprotocol.header import NtStatus

LOGGER = logging.getLogger(__name__)

CHUNK_SIZE = 1024 * 1024


# region Errors


class SMBBackupError(Exception):
    """Base class for all client errors."""

    translation_key = "unknown"


class CannotConnect(SMBBackupError):
    """The host is not reachable."""

    translation_key = "cannot_connect"


class PathNotFound(SMBBackupError):
    """The share, folder or file does not exist."""

    translation_key = "path_not_found"


class InvalidAuth(SMBBackupError):
    """Invalid username or password."""

    translation_key = "invalid_auth"


class AccessDenied(SMBBackupError):
    """The user is not allowed to access or change the path."""

    translation_key = "access_denied"


def to_client_error(exc: Exception) -> SMBBackupError:
    """Return the client error for an error of the SMB library."""
    if isinstance(exc, LogonFailure):
        return InvalidAuth(str(exc))
    if isinstance(exc, SMBOSError):
        if (
            exc.errno == errno.ENOENT
            or exc.ntstatus == NtStatus.STATUS_BAD_NETWORK_NAME
        ):
            return PathNotFound(str(exc))
        if exc.ntstatus == NtStatus.STATUS_ACCESS_DENIED:
            return AccessDenied(str(exc))
        return SMBBackupError(str(exc))
    # A lost connection can also raise plain socket errors
    if isinstance(exc, (ValueError, SMBConnectionClosed, OSError)):
        return CannotConnect(str(exc))
    return SMBBackupError(str(exc))


# endregion

# region Protocols


class Readable(Protocol):
    """Anything that can be read in blocks."""

    def read(self, n: int = -1, /) -> bytes:
        """Read up to n bytes, empty at the end."""
        ...


class Writable(Protocol):
    """Anything that can be written to in blocks."""

    def write(self, data: bytes, /) -> int:
        """Write data and return the number of bytes written."""
        ...


# endregion


def build_path(host: str, share: str, folder: str) -> str:
    r"""Return the path as \\host\share or \\host\share\folder."""
    return rf"\\{host}\{share}" + (rf"\{folder}" if folder else "")


@dataclass(frozen=True)
class SMBBackupClient:
    """Access to one folder on an SMB share."""

    host: str
    username: str
    password: str = field(repr=False)
    share: str
    folder: str = ""
    port: int = 445

    # region Connection

    @property
    def _root(self) -> str:
        r"""Return the path as \\host\share or \\host\share\folder."""
        return build_path(self.host, self.share, self.folder)

    @contextmanager
    def _connect(self, timeout: int = 10) -> Generator[dict[str, Any]]:
        """Open a session and yield the arguments for smbclient calls."""
        cache: dict[str, Any] = {}
        try:
            # smbclient uses the same client ID for all connections, then Samba
            # sometimes closes a new one while another one ends
            connection = Connection(
                uuid4(),
                self.host,
                port=self.port,
            )
            connection.connect(timeout=timeout)
            cache[f"{self.host.lower()}:{self.port}"] = connection

            smbclient.register_session(
                self.host,
                username=self.username,
                password=self.password,
                port=self.port,
                connection_cache=cache,
            )
            yield {"port": self.port, "connection_cache": cache}
        except (ValueError, OSError, SMBException) as exc:
            raise to_client_error(exc) from exc
        finally:
            smbclient.reset_connection_cache(
                fail_on_error=False, connection_cache=cache
            )

    # endregion

    # region Folder

    def check(self) -> None:
        """Raise an error if the folder is missing or not writable."""
        probe = rf"{self._root}\.smb_backup_test_{uuid4().hex}.partial"
        with self._connect() as options:
            with smbclient.open_file(probe, "wb", **options):
                pass
            smbclient.remove(probe, **options)

    def free_space(self) -> int:
        """Return the available space for the user in the folder."""
        with self._connect(timeout=3) as options:
            volume = smbclient.stat_volume(self._root, **options)
        available: int = volume.caller_available_size
        return available

    # endregion

    # region Files

    def upload(self, name: str, source: Readable) -> None:
        """Store source as a file, which only appears once it is complete."""
        target = rf"{self._root}\{name}"
        partial = rf"{target}.partial"

        with self._connect() as options:
            try:
                with smbclient.open_file(partial, "wb", **options) as file:
                    shutil.copyfileobj(source, file, CHUNK_SIZE)
                smbclient.replace(partial, target, **options)
            except BaseException:
                try:
                    smbclient.remove(partial, **options)
                except (SMBException, OSError, ValueError) as exc:
                    # Nothing is left behind if the file was never created
                    if not isinstance(exc, SMBOSError) or exc.errno != errno.ENOENT:
                        LOGGER.warning(
                            "Unfinished file %s may be left on the share: %s",
                            partial,
                            exc,
                        )
                raise

    def download(self, name: str, target: Writable) -> None:
        """Write the contents of a file to target."""
        with (
            self._connect() as options,
            smbclient.open_file(rf"{self._root}\{name}", "rb", **options) as file,
        ):
            shutil.copyfileobj(file, target, CHUNK_SIZE)

    def delete(self, name: str) -> None:
        """Delete a file."""
        with self._connect() as options:
            smbclient.remove(rf"{self._root}\{name}", **options)

    def read_metadata(self) -> dict[str, bytes]:
        """Return the metadata of all backups by file name without extension."""
        metadata: dict[str, bytes] = {}
        with self._connect(timeout=3) as options:
            names = set(smbclient.listdir(self._root, **options))
            for name in names:
                stem = name.removesuffix(".json")
                if (
                    stem == name or f"{stem}.tar" not in names
                ):  # no .json file, or its .tar is missing
                    continue
                with smbclient.open_file(
                    rf"{self._root}\{name}", "rb", **options
                ) as file:
                    metadata[stem] = file.read()

        return metadata

    # endregion
