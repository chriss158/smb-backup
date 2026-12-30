"""Helpers used by several tests."""

import logging
from typing import Any

import pytest
import smbclient
from homeassistant.components.backup import AgentBackup
from homeassistant.const import (
    CONF_HOST,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_USERNAME,
)
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry

from custom_components.smb_backup.client import CHUNK_SIZE, SMBBackupClient
from custom_components.smb_backup.const import CONF_FOLDER, CONF_SHARE, DOMAIN

ENTRY_DATA = {
    CONF_HOST: "nas.example",
    CONF_USERNAME: "backup-user",
    CONF_PASSWORD: "test-password",
    CONF_SHARE: "backup",
    CONF_FOLDER: "ha",
    CONF_PORT: 1445,
}

BACKUP = AgentBackup(
    addons=[],
    backup_id="abc123",
    database_included=True,
    date="2026-12-27T03:00:00+01:00",
    extra_metadata={},
    folders=[],
    homeassistant_included=True,
    homeassistant_version="2026.10.4",
    name='Before update: "core" 1/2?',
    protected=False,
    size=CHUNK_SIZE * 3,
)


def get_warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    """Return the warnings and errors that the integration has logged."""
    return [
        record.getMessage()
        for record in caplog.records
        if record.name.startswith("custom_components.smb_backup")
        and record.levelno >= logging.WARNING
    ]


async def setup_entry(
    hass: HomeAssistant, data: dict[str, Any], title: str = "Test storage"
) -> MockConfigEntry:
    """Add a config entry and set it up."""
    entry = MockConfigEntry(domain=DOMAIN, data=data, title=title)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def read_files(client: SMBBackupClient) -> dict[str, bytes]:
    """Return the names and contents of all files in the folder."""
    files = {}
    with client._connect() as options:
        for name in smbclient.listdir(client._root, **options):
            with smbclient.open_file(
                rf"{client._root}\{name}", "rb", **options
            ) as file:
                files[name] = file.read()
    return files
