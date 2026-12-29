"""Tests for the diagnostics."""

import json
from typing import Any
from unittest.mock import MagicMock

import pytest
from homeassistant.components.backup import AgentBackup
from homeassistant.components.diagnostics import REDACTED
from homeassistant.const import (
    CONF_BROADCAST_ADDRESS,
    CONF_HOST,
    CONF_MAC,
    CONF_PASSWORD,
    CONF_USERNAME,
)
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from pytest_homeassistant.components.diagnostics import (
    get_diagnostics_for_config_entry,
)
from pytest_homeassistant.typing import ClientSessionGenerator

from custom_components.smb_backup.client import CannotConnect, InvalidAuth

from .common import BACKUP, ENTRY_DATA, setup_entry

SECRETS = {
    CONF_HOST: "nas.example",
    CONF_USERNAME: "backup-user",
    CONF_PASSWORD: "test-password",
    CONF_MAC: "aa:bb:cc:dd:ee:ff",
}


CACHED_BACKUP = {
    "backup_id": BACKUP.backup_id,
    "date": BACKUP.date,
    "size": BACKUP.size,
}


@pytest.mark.parametrize(
    ("backups", "cached_backups"),
    [
        pytest.param(None, None, id="not-read-yet"),
        pytest.param({}, [], id="empty"),
        pytest.param({"file": BACKUP}, [CACHED_BACKUP], id="one-backup"),
    ],
)
@pytest.mark.parametrize(
    ("error", "connection"),
    [
        pytest.param(None, "ok", id="ok"),
        pytest.param(
            CannotConnect("nas.example is off"), "cannot_connect", id="host-off"
        ),
        pytest.param(
            InvalidAuth("backup-user was rejected"), "invalid_auth", id="invalid-auth"
        ),
    ],
)
async def test_diagnostics_contain_no_secrets(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    mock_check: MagicMock,
    backups: dict[str, AgentBackup] | None,
    cached_backups: list[dict[str, Any]] | None,
    error: Exception | None,
    connection: str,
) -> None:
    """The file can be attached to a public issue."""
    assert await async_setup_component(hass, "diagnostics", {})
    data = {**ENTRY_DATA, **SECRETS, CONF_BROADCAST_ADDRESS: "192.0.2.255"}
    # The default title contains the host
    entry = await setup_entry(hass, data, title="nas.example/backup/ha")
    if backups is not None:
        await entry.runtime_data.cache.async_update(backups)
    entry.runtime_data.pending_deletions.add("some-id")
    mock_check.side_effect = error

    result = await get_diagnostics_for_config_entry(hass, hass_client, entry)

    assert result == {
        "config": {**data, **dict.fromkeys(SECRETS, REDACTED)},
        "connection": connection,
        "cached_backups": cached_backups,
        "pending_deletions": 1,
    }
    text = json.dumps(result)
    # The name of a backup is chosen by the user and could be private
    private = [*SECRETS.values(), BACKUP.name]
    assert not [value for value in private if value in text]
