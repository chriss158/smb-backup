"""Tests for the SMB client.

The live tests need a local Samba server, see the live_client fixture.
They are skipped if it is not configured or not running.
"""

import os
import socket
from dataclasses import replace
from unittest.mock import patch

import pytest
from smbprotocol.exceptions import LogonFailure, SMBOSError
from smbprotocol.header import NtStatus

from custom_components.smb_storage.client import (
    CannotConnect,
    InvalidAuth,
    ShareNotFound,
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


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (ValueError("Failed to connect"), CannotConnect),
        (LogonFailure(), InvalidAuth),  # pyright: ignore[reportCallIssue]
        (
            SMBOSError(NtStatus.STATUS_BAD_NETWORK_NAME, r"\\nas.example\backup"),
            ShareNotFound,
        ),
    ],
)
def test_errors_are_translated(
    error: Exception, expected: type[SMBStorageError]
) -> None:
    """Library errors become client errors and the session is always closed."""
    with (
        patch("smbclient.register_session"),
        patch("smbclient.listdir", side_effect=error),
        patch("smbclient.reset_connection_cache") as reset,
        pytest.raises(expected) as exc_info,
    ):
        CLIENT.check()

    assert exc_info.value.__cause__ is error
    reset.assert_called_once()


@pytest.mark.parametrize(
    ("folder", "path"),
    [("", r"\\nas.example\backup"), ("ha", r"\\nas.example\backup\ha")],
)
def test_check_lists_configured_folder(folder: str, path: str) -> None:
    """The check accesses the share or the folder inside it."""
    with (
        patch("smbclient.register_session"),
        patch("smbclient.reset_connection_cache"),
        patch("smbclient.listdir") as listdir,
    ):
        replace(CLIENT, folder=folder).check()

    assert listdir.call_args.args == (path,)


def test_password_is_not_in_repr() -> None:
    """The password must not end up in logs."""
    assert "test-password" not in repr(CLIENT)


def test_live_check(live_client: SMBStorageClient) -> None:
    """The check succeeds with valid settings."""
    live_client.check()


def test_live_wrong_password(live_client: SMBStorageClient) -> None:
    """A wrong password is reported as invalid authentication."""
    with pytest.raises(InvalidAuth):
        replace(live_client, password="wrong-password").check()


@pytest.mark.parametrize(("share", "folder"), [("missing", ""), ("backup", "missing")])
def test_live_missing_share_or_folder(
    live_client: SMBStorageClient, share: str, folder: str
) -> None:
    """A missing share and a missing folder are both reported."""
    with pytest.raises(ShareNotFound):
        replace(live_client, share=share, folder=folder).check()


def test_live_server_not_reachable(live_client: SMBStorageClient) -> None:
    """A closed port is reported as a connection problem."""
    with pytest.raises(CannotConnect):
        replace(live_client, port=1).check()
