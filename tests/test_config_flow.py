# pyright: reportTypedDictNotRequiredAccess=false
"""Tests for the SMB Backup config flow."""

from collections.abc import Generator, Mapping
from typing import Any
from unittest.mock import MagicMock, patch

import probatio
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
from homeassistant.data_entry_flow import FlowResultType, section

from custom_components.smb_backup.client import (
    AccessDenied,
    CannotConnect,
    InvalidAuth,
    PathNotFound,
    SMBBackupClient,
    SMBBackupError,
)
from custom_components.smb_backup.config_flow import normalize_mac
from custom_components.smb_backup.const import CONF_FOLDER, CONF_SHARE, DOMAIN

from .common import BACKUP, ENTRY_DATA, setup_entry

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
    with patch.object(SMBBackupClient, "check", autospec=True) as check:
        yield check


def to_form(data: Mapping[str, Any]) -> dict[str, Any]:
    """Arrange the settings in sections, as the form sends them."""
    form = dict(data)
    for name, keys in {
        "wake_on_lan": (CONF_MAC, CONF_BROADCAST_ADDRESS),
        "advanced": (CONF_PORT,),
    }.items():
        form[name] = {key: form.pop(key) for key in keys if key in form}
    return form


def get_suggested_values(schema: probatio.Schema) -> dict[str, Any]:
    """Return the values a form is prefilled with, including its sections."""
    suggested: dict[str, Any] = {}
    for key, value in schema.schema.items():
        if isinstance(value, section):
            suggested[str(key)] = get_suggested_values(value.schema)
        elif key.description:
            suggested[str(key)] = key.description["suggested_value"]
    return suggested


async def configure(
    hass: HomeAssistant, flow_id: str, data: Mapping[str, Any]
) -> ConfigFlowResult:
    """Submit the form of an open dialog."""
    return await hass.config_entries.flow.async_configure(flow_id, to_form(data))


async def submit_form(
    hass: HomeAssistant, user_input: dict[str, Any]
) -> ConfigFlowResult:
    """Open the setup dialog and submit the form once."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert not result["errors"]

    return await configure(hass, result["flow_id"], user_input)


def get_collapsed(result: ConfigFlowResult) -> dict[str, bool]:
    """Return for each section of a form whether it is collapsed."""
    assert result["data_schema"] is not None
    return {
        str(key): value.options["collapsed"]
        for key, value in result["data_schema"].schema.items()
        if isinstance(value, section)
    }


async def test_only_sections_with_errors_are_open(hass: HomeAssistant) -> None:
    """Optional settings are hidden unless they have to be corrected."""
    all_collapsed = {"wake_on_lan": True, "advanced": True}
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert get_collapsed(result) == all_collapsed

    result = await configure(
        hass, result["flow_id"], {**USER_INPUT, CONF_MAC: "invalid"}
    )
    assert get_collapsed(result) == {"wake_on_lan": False, "advanced": True}

    # The next dialog must not be affected
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert get_collapsed(result) == all_collapsed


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
        SMBBackupClient(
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
        (SMBBackupError, "unknown"),
    ],
)
async def test_connection_error_can_be_corrected(
    hass: HomeAssistant,
    mock_check: MagicMock,
    exception: type[SMBBackupError],
    error: str,
) -> None:
    """Every connection error has its own message and the user can try again."""
    mock_check.side_effect = exception
    result = await submit_form(hass, USER_INPUT)

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}
    assert not hass.config_entries.async_entries(DOMAIN)

    mock_check.side_effect = None
    result = await configure(hass, result["flow_id"], USER_INPUT)

    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_invalid_mac_can_be_corrected(
    hass: HomeAssistant, mock_check: MagicMock
) -> None:
    """An invalid MAC address shows an error and the user can try again."""
    result = await submit_form(hass, {**USER_INPUT, CONF_MAC: "invalid"})

    assert result["type"] is FlowResultType.FORM
    # Home Assistant does not show errors of fields inside a section
    assert result["errors"] == {"wake_on_lan": "invalid_mac"}
    assert not hass.config_entries.async_entries(DOMAIN)
    mock_check.assert_not_called()

    result = await configure(
        hass, result["flow_id"], {**USER_INPUT, CONF_MAC: "aa:bb:cc:dd:ee:ff"}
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
    assert result["errors"] == {"wake_on_lan": "invalid_broadcast_address"}
    mock_check.assert_not_called()

    result = await configure(
        hass, result["flow_id"], {**USER_INPUT, CONF_BROADCAST_ADDRESS: "192.0.2.255"}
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


async def test_reconfigure_form_shows_current_values(hass: HomeAssistant) -> None:
    """The form is prefilled, but the password is not sent to the browser."""
    entry = await setup_entry(hass, ENTRY_DATA)

    result = await entry.start_reconfigure_flow(hass)

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure"
    assert result["data_schema"] is not None
    assert get_suggested_values(result["data_schema"]) == to_form(
        {key: value for key, value in ENTRY_DATA.items() if key != CONF_PASSWORD}
    )


@pytest.mark.parametrize(
    ("title", "new_title"),
    [
        (r"\\nas.example\backup\ha", r"\\new.example\backup\ha"),
        ("My storage", "My storage"),
    ],
)
async def test_reconfigure_replaces_settings(
    hass: HomeAssistant, title: str, new_title: str
) -> None:
    """New settings are used at once, a title chosen by the user is kept."""
    old_data = {**ENTRY_DATA, CONF_MAC: "aa:bb:cc:dd:ee:ff"}
    entry = await setup_entry(hass, old_data, title)
    new_data = {
        **ENTRY_DATA,
        CONF_HOST: "new.example",
        CONF_PASSWORD: "new-password",
        CONF_BROADCAST_ADDRESS: "192.0.2.255",
    }

    result = await entry.start_reconfigure_flow(hass)
    result = await configure(hass, result["flow_id"], new_data)
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.title == new_title
    # The MAC address was left empty, so it must be gone
    assert entry.data == new_data
    assert entry.runtime_data.client.host == "new.example"
    assert entry.runtime_data.client.password == "new-password"


async def test_reconfigure_error_can_be_corrected(
    hass: HomeAssistant, mock_check: MagicMock
) -> None:
    """Nothing is changed until the connection works."""
    entry = await setup_entry(hass, ENTRY_DATA)
    new_data = {**ENTRY_DATA, CONF_PASSWORD: "new-password"}
    result = await entry.start_reconfigure_flow(hass)

    mock_check.side_effect = InvalidAuth
    result = await configure(hass, result["flow_id"], new_data)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}
    assert entry.data == ENTRY_DATA

    mock_check.side_effect = None
    result = await configure(hass, result["flow_id"], new_data)
    await hass.async_block_till_done()
    assert result["reason"] == "reconfigure_successful"
    assert entry.data[CONF_PASSWORD] == "new-password"


async def test_reconfigure_rejects_folder_of_other_entry(hass: HomeAssistant) -> None:
    """Two entries must not use the same folder."""
    entry = await setup_entry(hass, ENTRY_DATA)
    other_data = {**ENTRY_DATA, CONF_FOLDER: "other"}
    await setup_entry(hass, other_data)

    result = await entry.start_reconfigure_flow(hass)
    result = await configure(hass, result["flow_id"], other_data)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data == ENTRY_DATA


@pytest.mark.parametrize(
    ("changes", "is_kept"),
    [({CONF_PASSWORD: "new-password"}, True), ({CONF_FOLDER: "other"}, False)],
)
async def test_reconfigure_forgets_backups_of_other_folder(
    hass: HomeAssistant, changes: dict[str, str], is_kept: bool
) -> None:
    """The cached list only belongs to the folder it was read from."""
    entry = await setup_entry(hass, ENTRY_DATA)
    await entry.runtime_data.cache.async_update({"file": BACKUP})

    result = await entry.start_reconfigure_flow(hass)
    await configure(hass, result["flow_id"], {**ENTRY_DATA, **changes})
    await hass.async_block_till_done()

    expected = {"file": BACKUP} if is_kept else None
    assert entry.runtime_data.cache.backups == expected


async def test_reauth_only_changes_credentials(
    hass: HomeAssistant, mock_check: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    """New credentials are checked first, all other settings are kept."""
    data = {**ENTRY_DATA, CONF_MAC: "aa:bb:cc:dd:ee:ff"}
    entry = await setup_entry(hass, data)
    credentials = {CONF_USERNAME: "new-user", CONF_PASSWORD: "new-password"}

    result = await entry.start_reauth_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"
    assert result["data_schema"] is not None
    # The password is not sent to the browser
    assert get_suggested_values(result["data_schema"]) == {
        CONF_USERNAME: ENTRY_DATA[CONF_USERNAME]
    }

    mock_check.side_effect = InvalidAuth
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], credentials
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}
    assert entry.data == data
    assert "Testing the connection, source: reauth" in caplog.text

    mock_check.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], credentials
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data == {**data, **credentials}
    assert entry.runtime_data.client.password == "new-password"
    assert "new-password" not in caplog.text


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
