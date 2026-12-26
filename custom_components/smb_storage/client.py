"""Blocking SMB client, does not depend on Home Assistant."""

from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

import smbclient
from smbprotocol.exceptions import LogonFailure, SMBOSError


class SMBStorageError(Exception):
    """Base class for all client errors."""


class CannotConnect(SMBStorageError):
    """The server is not reachable."""


class ShareNotFound(SMBStorageError):
    """The specified share does not exist."""


class InvalidAuth(SMBStorageError):
    """Invalid username or password."""


@dataclass(frozen=True)
class SMBStorageClient:
    """Access to one folder on an SMB share."""

    host: str
    username: str
    password: str = field(repr=False)
    share: str
    folder: str = ""
    port: int = 445

    @property
    def _root(self) -> str:
        r"""Return the path as \\host\share or \\host\share\folder."""
        return rf"\\{self.host}\{self.share}" + (
            rf"\{self.folder}" if self.folder else ""
        )

    @contextmanager
    def _connect(self) -> Generator[dict[str, Any]]:
        """Open a session and yield the arguments for smbclient calls."""
        cache: dict[str, Any] = {}
        try:
            smbclient.register_session(
                self.host,
                username=self.username,
                password=self.password,
                port=self.port,
                connection_timeout=10,
                connection_cache=cache,
            )
            yield {"port": self.port, "connection_cache": cache}
        except ValueError as exc:
            raise CannotConnect(str(exc)) from exc
        except LogonFailure as exc:
            raise InvalidAuth(str(exc)) from exc
        except SMBOSError as exc:
            raise ShareNotFound(str(exc)) from exc
        finally:
            smbclient.reset_connection_cache(
                fail_on_error=False, connection_cache=cache
            )

    def check(self) -> None:
        """Raise an error if the folder is not accessible."""
        with self._connect() as options:
            smbclient.listdir(self._root, **options)
