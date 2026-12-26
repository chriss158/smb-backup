"""Shared fixtures for the tests."""

import os
import socket
from collections.abc import Generator
from dataclasses import replace
from uuid import uuid4

import pytest
import smbclient

from custom_components.smb_storage.client import SMBStorageClient


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Load custom integrations in every test."""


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
