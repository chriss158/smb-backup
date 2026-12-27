# pyright: reportTypedDictNotRequiredAccess=false
"""Tests for the SMB Storage config flow."""

from collections.abc import Generator
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from homeassistant.config_entries import SOURCE_USER, ConfigFlowResult
from homeassistant.const import (
    CONF_BROADCAST_ADDRESS,
    CONF_HOST,
    CONF_MAC,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_USERNAME,
)
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.smb_storage.client import (
    AccessDenied,
    CannotConnect,
    InvalidAuth,
    PathNotFound,
    SMBStorageClient,
    SMBStorageError,
)
from custom_components.smb_storage.config_flow import normalize_mac
from custom_components.smb_storage.const import CONF_FOLDER, CONF_SHARE, DOMAIN

# Only the required fields, as sent by the form when the optional ones are empty.
USER_INPUT = {
    CONF_HOST: "nas.example",
    CONF_USERNAME: "backup-user",
    CONF_PASSWORD: "test-password",
    CONF_SHARE: "backup",
}


@pytest.fixture(autouse=True)
def mock_check() -> Generator[MagicMock]:
    """Replace the connection check, it succeeds unless a test changes that."""
    with patch.object(SMBStorageClient, "check", autospec=True) as check:
        yield check


async def submit_form(
    hass: HomeAssistant, user_input: dict[str, Any]
) -> ConfigFlowResult:
    """Open the setup dialog and submit the form once."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert not result["errors"]

    return await hass.config_entries.flow.async_configure(result["flow_id"], user_input)


async def test_create_entry_with_all_fields(hass: HomeAssistant) -> None:
    """All fields are stored and the MAC address is normalized."""
    result = await submit_form(
        hass,
        {
            **USER_INPUT,
            CONF_PORT: 1445,
            CONF_FOLDER: "ha",
            CONF_MAC: "AA-BB-CC-DD-EE-FF",
            CONF_BROADCAST_ADDRESS: " 192.0.2.255 ",
        },
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == r"\\nas.example\backup\ha"
    assert result["data"] == {
        **USER_INPUT,
        CONF_PORT: 1445,
        CONF_FOLDER: "ha",
        CONF_MAC: "aa:bb:cc:dd:ee:ff",
        CONF_BROADCAST_ADDRESS: "192.0.2.255",
    }


async def test_create_entry_without_optional_fields(hass: HomeAssistant) -> None:
    """Folder and MAC address can be left empty, the port has a default."""
    result = await submit_form(hass, USER_INPUT)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == r"\\nas.example\backup"
    assert result["data"] == {
        **USER_INPUT,
        CONF_PORT: 445,
        CONF_FOLDER: "",
        CONF_BROADCAST_ADDRESS: "255.255.255.255",
    }


async def test_connection_is_checked_with_user_input(
    hass: HomeAssistant, mock_check: MagicMock
) -> None:
    """The connection is tested with exactly the values from the form."""
    await submit_form(hass, {**USER_INPUT, CONF_PORT: 1445, CONF_FOLDER: "ha"})

    mock_check.assert_called_once_with(
        SMBStorageClient(
            host="nas.example",
            username="backup-user",
            password="test-password",
            share="backup",
            folder="ha",
            port=1445,
        )
    )


@pytest.mark.parametrize(
    ("exception", "error"),
    [
        (CannotConnect, "cannot_connect"),
        (InvalidAuth, "invalid_auth"),
        (PathNotFound, "path_not_found"),
        (AccessDenied, "access_denied"),
        (SMBStorageError, "unknown"),
    ],
)
async def test_connection_error_can_be_corrected(
    hass: HomeAssistant,
    mock_check: MagicMock,
    exception: type[SMBStorageError],
    error: str,
) -> None:
    """Every connection error has its own message and the user can try again."""
    mock_check.side_effect = exception
    result = await submit_form(hass, USER_INPUT)

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}
    assert not hass.config_entries.async_entries(DOMAIN)

    mock_check.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_invalid_mac_can_be_corrected(
    hass: HomeAssistant, mock_check: MagicMock
) -> None:
    """An invalid MAC address shows an error and the user can try again."""
    result = await submit_form(hass, {**USER_INPUT, CONF_MAC: "invalid"})

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_MAC: "invalid_mac"}
    assert not hass.config_entries.async_entries(DOMAIN)
    mock_check.assert_not_called()

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**USER_INPUT, CONF_MAC: "aa:bb:cc:dd:ee:ff"}
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_MAC] == "aa:bb:cc:dd:ee:ff"


@pytest.mark.parametrize("address", ["invalid", "192.0.2", "192.0.2.256", "::1"])
async def test_invalid_broadcast_address_can_be_corrected(
    hass: HomeAssistant, mock_check: MagicMock, address: str
) -> None:
    """Only IPv4 addresses are accepted and the user can try again."""
    result = await submit_form(hass, {**USER_INPUT, CONF_BROADCAST_ADDRESS: address})

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_BROADCAST_ADDRESS: "invalid_broadcast_address"}
    mock_check.assert_not_called()

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**USER_INPUT, CONF_BROADCAST_ADDRESS: "192.0.2.255"}
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY


@pytest.mark.parametrize("optional_input", [{}, {CONF_FOLDER: "ha"}])
async def test_duplicate_is_rejected(
    hass: HomeAssistant, optional_input: dict[str, str]
) -> None:
    """The same host, share and folder can only be configured once."""
    user_input = {**USER_INPUT, **optional_input}
    await submit_form(hass, user_input)

    result = await submit_form(hass, user_input)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1


async def test_same_share_with_other_folder(hass: HomeAssistant) -> None:
    """Different folders on the same share are separate entries."""
    await submit_form(hass, USER_INPUT)

    result = await submit_form(hass, {**USER_INPUT, CONF_FOLDER: "ha"})

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert len(hass.config_entries.async_entries(DOMAIN)) == 2


@pytest.mark.parametrize(
    "mac",
    ["aa:bb:cc:dd:ee:ff", "AA-BB-CC-DD-EE-FF", "aabb.ccdd.eeff", " AABBCCDDEEFF "],
)
def test_normalize_mac(mac: str) -> None:
    """Common notations result in the same MAC address."""
    assert normalize_mac(mac) == "aa:bb:cc:dd:ee:ff"


@pytest.mark.parametrize(
    "mac",
    ["", "invalid", "zz:zz:zz:zz:zz:zz", "aa:bb:cc:dd:ee", "aa:bb:cc:dd:ee:ff:00"],
)
def test_normalize_mac_rejects_invalid_values(mac: str) -> None:
    """Anything else raises an error."""
    with pytest.raises(ValueError):
        normalize_mac(mac)
