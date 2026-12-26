"""Tests for setting up and unloading SMB Storage."""

from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import (
    CONF_HOST,
    CONF_MAC,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_USERNAME,
)
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.smb_storage.client import CannotConnect, SMBStorageClient
from custom_components.smb_storage.const import CONF_FOLDER, CONF_SHARE, DOMAIN

ENTRY_DATA = {
    CONF_HOST: "nas.example",
    CONF_USERNAME: "backup-user",
    CONF_PASSWORD: "test-password",
    CONF_SHARE: "backup",
    CONF_FOLDER: "ha",
    CONF_PORT: 1445,
}
MAC = "aa:bb:cc:dd:ee:ff"


async def setup_entry(hass: HomeAssistant, data: dict[str, Any]) -> MockConfigEntry:
    """Add a config entry and set it up."""
    entry = MockConfigEntry(domain=DOMAIN, data=data)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_setup_does_not_contact_the_server(hass: HomeAssistant) -> None:
    """The setup succeeds without connecting to or waking the server."""
    with (
        patch.object(SMBStorageClient, "check", side_effect=CannotConnect) as check,
        patch("custom_components.smb_storage.wol.send_magic_packet") as send,
    ):
        entry = await setup_entry(hass, {**ENTRY_DATA, CONF_MAC: MAC})

    assert entry.state is ConfigEntryState.LOADED
    check.assert_not_called()
    send.assert_not_called()


async def test_client_uses_entry_data(hass: HomeAssistant) -> None:
    """The client gets the data entered by the user."""
    entry = await setup_entry(hass, ENTRY_DATA)

    assert entry.runtime_data.client == SMBStorageClient(
        host="nas.example",
        username="backup-user",
        password="test-password",
        share="backup",
        folder="ha",
        port=1445,
    )


async def test_waker_uses_client_and_mac(hass: HomeAssistant) -> None:
    """The waker checks the share and wakes the configured MAC address."""
    entry = await setup_entry(hass, {**ENTRY_DATA, CONF_MAC: MAC})
    waker = entry.runtime_data.waker

    with (
        patch.object(
            SMBStorageClient, "check", side_effect=[CannotConnect, None]
        ) as check,
        patch("custom_components.smb_storage.wol.send_magic_packet") as send,
        patch.object(waker, "_interval", 0),
    ):
        await waker.async_ensure_ready()

    assert check.call_count == 2
    send.assert_called_once_with(MAC, "255.255.255.255")


async def test_without_mac_the_server_is_not_woken(hass: HomeAssistant) -> None:
    """The MAC address is optional."""
    entry = await setup_entry(hass, ENTRY_DATA)

    with (
        patch.object(SMBStorageClient, "check", side_effect=CannotConnect),
        patch("custom_components.smb_storage.wol.send_magic_packet") as send,
        pytest.raises(CannotConnect),
    ):
        await entry.runtime_data.waker.async_ensure_ready()

    send.assert_not_called()


async def test_unload(hass: HomeAssistant) -> None:
    """The entry can be unloaded."""
    entry = await setup_entry(hass, ENTRY_DATA)

    assert await hass.config_entries.async_unload(entry.entry_id)

    assert entry.state is ConfigEntryState.NOT_LOADED
