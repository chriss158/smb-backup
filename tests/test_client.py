"""Tests for the SMB client.

The live tests need a local Samba server, see the live_client fixture.
They are skipped if it is not configured or not running.
"""

import io
import os
import socket
from collections.abc import Generator
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

import pytest
import smbclient
from smbprotocol.exceptions import (
    LogonFailure,
    SMBConnectionClosed,
    SMBException,
    SMBOSError,
)
from smbprotocol.header import NtStatus

from custom_components.smb_storage.client import (
    CHUNK_SIZE,
    AccessDenied,
    CannotConnect,
    InvalidAuth,
    PathNotFound,
    SMBStorageClient,
    SMBStorageError,
)

CLIENT = SMBStorageClient(
    host="nas.example",
    username="backup-user",
    password="test-password",
    share="backup",
)


@pytest.fixture
def live_client(socket_enabled: None) -> SMBStorageClient:
    """Return a client for the local Samba server or skip the test."""
    username = os.environ.get("SMB_TEST_USERNAME")
    password = os.environ.get("SMB_TEST_PASSWORD")
    port = int(os.environ.get("SMB_TEST_PORT", "14450"))
    if not username or not password:
        pytest.skip("SMB_TEST_USERNAME and SMB_TEST_PASSWORD are not set")

    try:
        socket.create_connection(("127.0.0.1", port), timeout=1).close()
    except OSError:
        pytest.skip(f"No Samba server on port {port}")

    return SMBStorageClient(
        host="127.0.0.1",
        username=username,
        password=password,
        share="backup",
        port=port,
    )


@pytest.fixture
def live_folder(live_client: SMBStorageClient) -> Generator[SMBStorageClient]:
    """Return a client for a new, empty folder that is deleted afterwards."""
    client = replace(live_client, folder=f"test-{uuid4().hex}")
    with client._connect() as options:
        smbclient.mkdir(client._root, **options)
    yield client
    with client._connect() as options:
        for name in smbclient.listdir(client._root, **options):
            smbclient.remove(rf"{client._root}\{name}", **options)
        smbclient.rmdir(client._root, **options)


def read_files(client: SMBStorageClient) -> dict[str, bytes]:
    """Return the names and contents of all files in the folder."""
    files = {}
    with client._connect() as options:
        for name in smbclient.listdir(client._root, **options):
            with smbclient.open_file(
                rf"{client._root}\{name}", "rb", **options
            ) as file:
                files[name] = file.read()
    return files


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
            SMBStorageError,
        ),
        (SMBConnectionClosed("Connection lost"), CannotConnect),
        (SMBException("Unexpected"), SMBStorageError),
    ],
)
def test_errors_are_translated(
    error: Exception, expected: type[SMBStorageError]
) -> None:
    """Library errors become client errors and the session is always closed."""
    with (
        patch("smbclient.register_session"),
        patch("smbclient.remove", side_effect=error),
        patch("smbclient.reset_connection_cache") as reset,
        pytest.raises(expected) as exc_info,
    ):
        CLIENT.delete("backup.tar")

    assert type(exc_info.value) is expected
    assert exc_info.value.__cause__ is error
    reset.assert_called_once()


@pytest.mark.parametrize(
    ("folder", "path"),
    [("", r"\\nas.example\backup"), ("ha", r"\\nas.example\backup\ha")],
)
def test_check_writes_to_configured_folder(folder: str, path: str) -> None:
    """The check creates and deletes a file in the share or the folder inside it."""
    with (
        patch("smbclient.register_session"),
        patch("smbclient.reset_connection_cache"),
        patch("smbclient.open_file") as open_file,
        patch("smbclient.remove") as remove,
    ):
        replace(CLIENT, folder=folder).check()

    probe = rf"{path}\.smb_storage_test.partial"
    assert open_file.call_args.args == (probe, "wb")
    assert remove.call_args.args == (probe,)


def test_list_files_ignores_partial_uploads() -> None:
    """Files of an aborted upload are not listed."""
    with (
        patch("smbclient.register_session"),
        patch("smbclient.reset_connection_cache"),
        patch("smbclient.listdir", return_value=["a.tar", "b.tar.partial"]),
    ):
        assert CLIENT.list_files() == ["a.tar"]


def test_password_is_not_in_repr() -> None:
    """The password must not end up in logs."""
    assert "test-password" not in repr(CLIENT)


def test_live_check(live_folder: SMBStorageClient) -> None:
    """The check succeeds with valid settings and leaves no file behind."""
    live_folder.check()

    assert read_files(live_folder) == {}


def test_live_wrong_password(live_client: SMBStorageClient) -> None:
    """A wrong password is reported as invalid authentication."""
    with pytest.raises(InvalidAuth):
        replace(live_client, password="wrong-password").check()


@pytest.mark.parametrize(("share", "folder"), [("missing", ""), ("backup", "missing")])
def test_live_missing_share_or_folder(
    live_client: SMBStorageClient, share: str, folder: str
) -> None:
    """A missing share and a missing folder are both reported."""
    with pytest.raises(PathNotFound):
        replace(live_client, share=share, folder=folder).check()


def test_live_server_not_reachable(live_client: SMBStorageClient) -> None:
    """A closed port is reported as a connection problem."""
    with pytest.raises(CannotConnect):
        replace(live_client, port=1).check()


@pytest.mark.parametrize("size", [0, 10, CHUNK_SIZE * 2 + 1])
def test_live_upload(live_folder: SMBStorageClient, size: int) -> None:
    """The uploaded file is identical and no partial file is left."""
    data = os.urandom(size)

    live_folder.upload("backup.tar", io.BytesIO(data))

    assert read_files(live_folder) == {"backup.tar": data}


def test_live_upload_replaces_existing_file(live_folder: SMBStorageClient) -> None:
    """Uploading the same name again replaces the file."""
    live_folder.upload("backup.tar", io.BytesIO(b"old"))
    live_folder.upload("backup.tar", io.BytesIO(b"new"))

    assert read_files(live_folder) == {"backup.tar": b"new"}


def test_live_failed_upload_keeps_existing_file(live_folder: SMBStorageClient) -> None:
    """A failed upload leaves neither a partial nor a damaged file."""
    live_folder.upload("backup.tar", io.BytesIO(b"old"))

    with pytest.raises(RuntimeError, match="Upload aborted"):
        live_folder.upload("backup.tar", FailingSource())

    assert read_files(live_folder) == {"backup.tar": b"old"}


@pytest.mark.parametrize("size", [0, 10, CHUNK_SIZE * 2 + 1])
def test_live_download(live_folder: SMBStorageClient, size: int) -> None:
    """A downloaded file is identical to the uploaded one."""
    data = os.urandom(size)
    live_folder.upload("backup.tar", io.BytesIO(data))
    target = io.BytesIO()

    live_folder.download("backup.tar", target)

    assert target.getvalue() == data


def test_live_list_and_delete(live_folder: SMBStorageClient) -> None:
    """Only the given file is deleted."""
    assert live_folder.list_files() == []
    live_folder.upload("a.tar", io.BytesIO(b"a"))
    live_folder.upload("b.tar", io.BytesIO(b"b"))
    assert sorted(live_folder.list_files()) == ["a.tar", "b.tar"]

    live_folder.delete("a.tar")

    assert live_folder.list_files() == ["b.tar"]


def test_live_missing_file(live_folder: SMBStorageClient) -> None:
    """Deleting or downloading a missing file is reported."""
    with pytest.raises(PathNotFound):
        live_folder.delete("missing.tar")
    with pytest.raises(PathNotFound):
        live_folder.download("missing.tar", io.BytesIO())
