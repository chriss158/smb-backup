"""Helpers used by several tests."""

from typing import Any

import smbclient
from homeassistant.const import (
    CONF_HOST,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_USERNAME,
)
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.smb_storage.client import SMBStorageClient
from custom_components.smb_storage.const import CONF_FOLDER, CONF_SHARE, DOMAIN

ENTRY_DATA = {
    CONF_HOST: "nas.example",
    CONF_USERNAME: "backup-user",
    CONF_PASSWORD: "test-password",
    CONF_SHARE: "backup",
    CONF_FOLDER: "ha",
    CONF_PORT: 1445,
}


async def setup_entry(
    hass: HomeAssistant, data: dict[str, Any], title: str = "Test storage"
) -> MockConfigEntry:
    """Add a config entry and set it up."""
    entry = MockConfigEntry(domain=DOMAIN, data=data, title=title)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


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
