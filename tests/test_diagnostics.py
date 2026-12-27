"""Tests for the diagnostics."""

import json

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
from pytest_homeassistant_custom_component.components.diagnostics import (
    get_diagnostics_for_config_entry,
)
from pytest_homeassistant_custom_component.typing import ClientSessionGenerator

from .common import BACKUP, ENTRY_DATA, setup_entry

SECRETS = {
    CONF_HOST: "nas.example",
    CONF_USERNAME: "backup-user",
    CONF_PASSWORD: "test-password",
    CONF_MAC: "aa:bb:cc:dd:ee:ff",
}


@pytest.mark.parametrize(
    ("backups", "count"), [(None, None), ({}, 0), ({"file": BACKUP}, 1)]
)
async def test_diagnostics_contain_no_secrets(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    backups: dict[str, AgentBackup] | None,
    count: int | None,
) -> None:
    """The file can be attached to a public issue."""
    assert await async_setup_component(hass, "diagnostics", {})
    data = {**ENTRY_DATA, **SECRETS, CONF_BROADCAST_ADDRESS: "192.0.2.255"}
    # The default title contains the host
    entry = await setup_entry(hass, data, title=r"\\nas.example\backup\ha")
    if backups is not None:
        await entry.runtime_data.cache.async_update(backups)

    result = await get_diagnostics_for_config_entry(hass, hass_client, entry)

    assert result == {
        "config": {**data, **dict.fromkeys(SECRETS, REDACTED)},
        "cached_backups": count,
        "woken_by_us": False,
    }
    text = json.dumps(result)
    assert not [secret for secret in SECRETS.values() if secret in text]
