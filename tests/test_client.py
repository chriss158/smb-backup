"""Tests for the SMB client.

The live tests need a local Samba server, see live_client in conftest.py.
They are skipped if it is not configured or not running.
"""

import io
import os
from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from unittest.mock import MagicMock, patch

import pytest
from smbclient import SMBStatVolumeResult
from smbprotocol.connection import Connection
from smbprotocol.exceptions import (
    LogonFailure,
    SMBConnectionClosed,
    SMBException,
    SMBOSError,
)
from smbprotocol.header import NtStatus

from custom_components.smb_backup.client import (
    CHUNK_SIZE,
    AccessDenied,
    CannotConnect,
    InvalidAuth,
    PathNotFound,
    SMBBackupClient,
    SMBBackupError,
)

from .common import get_warnings, read_files

CLIENT = SMBBackupClient(
    host="nas.example",
    username="backup-user",
    password="test-password",
    share="backup",
)


class FailingSource:
    """Source that fails after the first block."""

    def __init__(self) -> None:
        """Start with one block left."""
        self._blocks = [b"x" * CHUNK_SIZE]

    def read(self, n: int = -1, /) -> bytes:
        """Return one block, then raise an error."""
        if not self._blocks:
            raise RuntimeError("Upload aborted")
        return self._blocks.pop()


@pytest.fixture
def mock_register() -> Generator[MagicMock]:
    """Replace everything that needs the network to open and close a session."""
    with (
        patch.object(Connection, "connect"),
        patch.object(Connection, "disconnect"),
        patch("smbclient.register_session") as register,
    ):
        yield register


def test_each_connection_has_its_own_client_id(mock_register: MagicMock) -> None:
    """Samba may close a new connection if another one with the same ID ends."""
    connections: list[Connection] = []
    mock_register.side_effect = lambda *args, connection_cache, **kwargs: (
        connections.extend(connection_cache.values())
    )

    with patch("smbclient.remove"):
        CLIENT.delete("a.tar")
        CLIENT.delete("b.tar")

    first, second = connections
    assert first.client_guid != second.client_guid


@pytest.mark.usefixtures("mock_register")
@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (ValueError("Failed to connect"), CannotConnect),
        (LogonFailure(), InvalidAuth),  # pyright: ignore[reportCallIssue]
        (
            SMBOSError(NtStatus.STATUS_BAD_NETWORK_NAME, r"\\nas.example\backup"),
            PathNotFound,
        ),
        (
            SMBOSError(NtStatus.STATUS_NOT_FOUND, r"\\nas.example\backup"),
            PathNotFound,
        ),
        (
            SMBOSError(NtStatus.STATUS_ACCESS_DENIED, r"\\nas.example\backup"),
            AccessDenied,
        ),
        (
            SMBOSError(NtStatus.STATUS_DISK_FULL, r"\\nas.example\backup"),
            SMBBackupError,
        ),
        (SMBConnectionClosed("Connection lost"), CannotConnect),
        (BrokenPipeError("Connection lost"), CannotConnect),
        (SMBException("Unexpected"), SMBBackupError),
    ],
)
def test_errors_are_translated(
    error: Exception, expected: type[SMBBackupError]
) -> None:
    """Library errors become client errors and the session is always closed."""
    with (
        patch("smbclient.remove", side_effect=error),
        patch("smbclient.reset_connection_cache") as reset,
        pytest.raises(expected) as exc_info,
    ):
        CLIENT.delete("backup.tar")

    assert type(exc_info.value) is expected
    assert exc_info.value.__cause__ is error
    reset.assert_called_once()


@pytest.mark.usefixtures("mock_register")
@pytest.mark.parametrize(
    ("remove_error", "logged"),
    [
        (None, False),
        (SMBOSError(NtStatus.STATUS_OBJECT_NAME_NOT_FOUND, "x.partial"), False),
        (SMBConnectionClosed("Connection lost"), True),
    ],
)
def test_leftover_partial_file_is_logged(
    caplog: pytest.LogCaptureFixture, remove_error: Exception | None, logged: bool
) -> None:
    """A warning names the unfinished file, but only if it may still exist."""
    with (
        patch("smbclient.open_file", side_effect=SMBException("Upload failed")),
        patch("smbclient.remove", side_effect=remove_error),
        pytest.raises(SMBBackupError, match="Upload failed"),
    ):
        CLIENT.upload("backup.tar", io.BytesIO(b"data"))

    assert ["backup.tar.partial" in text for text in get_warnings(caplog)] == (
        [True] if logged else []
    )


@pytest.mark.usefixtures("mock_register")
@pytest.mark.parametrize(
    ("folder", "path"),
    [("", r"\\nas.example\backup"), ("ha", r"\\nas.example\backup\ha")],
)
def test_check_writes_to_configured_folder(folder: str, path: str) -> None:
    """The check creates and deletes a file in the share or the folder inside it."""
    with (
        patch("smbclient.open_file") as open_file,
        patch("smbclient.remove") as remove,
    ):
        replace(CLIENT, folder=folder).check()

    probe, mode = open_file.call_args.args
    assert probe.startswith(rf"{path}\.smb_backup_test")
    assert probe.endswith(".partial")
    assert mode == "wb"
    assert remove.call_args.args == (probe,)


@pytest.mark.usefixtures("mock_register")
def test_upload_gets_its_final_name_last() -> None:
    """The file is written under a temporary name until it is complete."""
    with (
        patch("smbclient.open_file") as open_file,
        patch("smbclient.replace") as rename,
    ):
        CLIENT.upload("a.tar", io.BytesIO(b"data"))

    path = r"\\nas.example\backup\a.tar"
    assert open_file.call_args.args == (f"{path}.partial", "wb")
    file = open_file.return_value.__enter__.return_value
    file.write.assert_called_once_with(b"data")
    assert rename.call_args.args == (f"{path}.partial", path)


@pytest.mark.usefixtures("mock_register")
def test_download_copies_the_file() -> None:
    """The contents of the file end up in the target."""
    target = io.BytesIO()

    with patch("smbclient.open_file", return_value=io.BytesIO(b"data")) as open_file:
        CLIENT.download("a.tar", target)

    assert open_file.call_args.args == (r"\\nas.example\backup\a.tar", "rb")
    assert target.getvalue() == b"data"


@pytest.mark.usefixtures("mock_register")
def test_read_metadata_needs_the_archive() -> None:
    """Only metadata with a complete archive next to it is returned."""
    names = [
        *("a.tar", "a.json"),
        *("partial.tar.partial", "partial.json"),
        "only_archive.tar",
        "only_metadata.json",
    ]
    with (
        patch("smbclient.listdir", return_value=names),
        patch("smbclient.open_file", return_value=io.BytesIO(b"{}")),
    ):
        assert CLIENT.read_metadata() == {"a": b"{}"}


@pytest.mark.usefixtures("mock_register")
def test_free_space_respects_the_quota_of_the_user() -> None:
    """The space that the user can use counts, not that of the whole disk."""
    volume = SMBStatVolumeResult(
        total_size=1000, caller_available_size=200, actual_available_size=500
    )

    with patch("smbclient.stat_volume", return_value=volume) as stat_volume:
        assert replace(CLIENT, folder="ha").free_space() == 200

    assert stat_volume.call_args.args == (r"\\nas.example\backup\ha",)


def test_live_free_space(live_folder: SMBBackupClient) -> None:
    """A real server reports the free space."""
    assert live_folder.free_space() > 0


def test_password_is_not_in_repr() -> None:
    """The password must not end up in logs."""
    assert "test-password" not in repr(CLIENT)


def test_live_wrong_password(live_client: SMBBackupClient) -> None:
    """A wrong password is reported as invalid authentication."""
    with pytest.raises(InvalidAuth):
        replace(live_client, password="wrong-password").check()


@pytest.mark.parametrize(("share", "folder"), [("missing", ""), ("backup", "missing")])
def test_live_missing_share_or_folder(
    live_client: SMBBackupClient, share: str, folder: str
) -> None:
    """A missing share and a missing folder are both reported."""
    with pytest.raises(PathNotFound):
        replace(live_client, share=share, folder=folder).check()


def test_live_server_not_reachable(live_client: SMBBackupClient) -> None:
    """A closed port is reported as a connection problem."""
    with pytest.raises(CannotConnect):
        replace(live_client, port=1).check()


@pytest.mark.parametrize("size", [0, 10, CHUNK_SIZE * 2 + 1])
def test_live_upload(live_folder: SMBBackupClient, size: int) -> None:
    """The uploaded file is identical and no partial file is left."""
    data = os.urandom(size)

    live_folder.upload("backup.tar", io.BytesIO(data))

    assert read_files(live_folder) == {"backup.tar": data}


def test_live_upload_replaces_existing_file(live_folder: SMBBackupClient) -> None:
    """Uploading the same name again replaces the file."""
    live_folder.upload("backup.tar", io.BytesIO(b"old"))
    live_folder.upload("backup.tar", io.BytesIO(b"new"))

    assert read_files(live_folder) == {"backup.tar": b"new"}


def test_live_failed_upload_keeps_existing_file(live_folder: SMBBackupClient) -> None:
    """A failed upload leaves neither a partial nor a damaged file."""
    live_folder.upload("backup.tar", io.BytesIO(b"old"))

    with pytest.raises(RuntimeError, match="Upload aborted"):
        live_folder.upload("backup.tar", FailingSource())

    assert read_files(live_folder) == {"backup.tar": b"old"}


@pytest.mark.parametrize("size", [0, 10, CHUNK_SIZE * 2 + 1])
def test_live_download(live_folder: SMBBackupClient, size: int) -> None:
    """A downloaded file is identical to the uploaded one."""
    data = os.urandom(size)
    live_folder.upload("backup.tar", io.BytesIO(data))
    target = io.BytesIO()

    live_folder.download("backup.tar", target)

    assert target.getvalue() == data


def test_live_delete(live_folder: SMBBackupClient) -> None:
    """Only the given file is deleted."""
    live_folder.upload("a.tar", io.BytesIO(b"a"))
    live_folder.upload("b.tar", io.BytesIO(b"b"))

    live_folder.delete("a.tar")

    assert read_files(live_folder) == {"b.tar": b"b"}


def test_live_read_metadata(live_folder: SMBBackupClient) -> None:
    """Only metadata with an archive next to it is returned."""
    for name in ("a.tar", "a.json", "only_archive.tar", "only_metadata.json"):
        live_folder.upload(name, io.BytesIO(name.encode()))

    assert live_folder.read_metadata() == {"a": b"a.json"}


def test_live_concurrent_checks(live_folder: SMBBackupClient) -> None:
    """Checks at the same time do not disturb each other or leave files behind."""
    with ThreadPoolExecutor(max_workers=5) as executor:
        checks = [executor.submit(live_folder.check) for _ in range(25)]
    for check in checks:
        check.result()

    assert read_files(live_folder) == {}


def test_live_missing_file(live_folder: SMBBackupClient) -> None:
    """Deleting or downloading a missing file is reported."""
    with pytest.raises(PathNotFound):
        live_folder.delete("missing.tar")
    with pytest.raises(PathNotFound):
        live_folder.download("missing.tar", io.BytesIO())
