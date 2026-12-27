"""Shared fixtures for the tests."""

import os
import socket
from collections.abc import Generator
from dataclasses import replace
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
import smbclient

from custom_components.smb_backup.client import SMBBackupClient


@pytest.fixture(autouse=True)
def mock_free_space(request: pytest.FixtureRequest) -> Generator[MagicMock | None]:
    """Replace the query of the sensor in all tests that use Home Assistant."""
    if "hass" not in request.fixturenames:
        yield None
        return
    with patch.object(
        SMBBackupClient, "free_space", return_value=20 * 1024**3
    ) as free_space:
        yield free_space


@pytest.fixture
def live_client(socket_enabled: None) -> SMBBackupClient:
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

    return SMBBackupClient(
        host="127.0.0.1",
        username=username,
        password=password,
        share="backup",
        port=port,
    )


@pytest.fixture
def live_folder(live_client: SMBBackupClient) -> Generator[SMBBackupClient]:
    """Return a client for a new, empty folder that is deleted afterwards."""
    client = replace(live_client, folder=f"test-{uuid4().hex}")
    with client._connect() as options:
        smbclient.mkdir(client._root, **options)
    yield client
    with client._connect() as options:
        for name in smbclient.listdir(client._root, **options):
            smbclient.remove(rf"{client._root}\{name}", **options)
        smbclient.rmdir(client._root, **options)
