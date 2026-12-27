"""Tests for setting up and unloading SMB Storage."""

from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_BROADCAST_ADDRESS, CONF_MAC
from homeassistant.core import HomeAssistant

from custom_components.smb_storage.client import CannotConnect, SMBStorageClient

from .common import ENTRY_DATA, setup_entry

MAC = "aa:bb:cc:dd:ee:ff"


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


@pytest.mark.parametrize(
    ("data", "address"),
    [
        # Entries created by the first versions do not contain an address
        ({}, "255.255.255.255"),
        ({CONF_BROADCAST_ADDRESS: "192.0.2.255"}, "192.0.2.255"),
    ],
)
async def test_waker_uses_entry_data(
    hass: HomeAssistant, data: dict[str, str], address: str
) -> None:
    """The waker checks the share and wakes the configured MAC address."""
    entry = await setup_entry(hass, {**ENTRY_DATA, CONF_MAC: MAC, **data})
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
    send.assert_called_once_with(MAC, address)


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
