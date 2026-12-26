"""Tests for the backup agent."""

from unittest.mock import MagicMock

import pytest
from homeassistant.components.backup import async_get_manager
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from custom_components.smb_storage.backup import async_register_backup_agents_listener
from custom_components.smb_storage.const import (
    CONF_FOLDER,
    DATA_BACKUP_AGENT_LISTENERS,
    DOMAIN,
)

from .common import ENTRY_DATA, setup_entry


@pytest.fixture(autouse=True)
async def setup_backup(hass: HomeAssistant) -> None:
    """Set up the backup integration of Home Assistant."""
    assert await async_setup_component(hass, "backup", {})
    await hass.async_block_till_done()


def get_agents(hass: HomeAssistant) -> dict[str, str]:
    """Return ID and name of our agents, as known by the backup manager."""
    return {
        agent_id: agent.name
        for agent_id, agent in async_get_manager(hass).backup_agents.items()
        if agent.domain == DOMAIN
    }


async def test_agent_appears_and_disappears(hass: HomeAssistant) -> None:
    """The manager is notified when an entry is loaded or unloaded."""
    assert get_agents(hass) == {}

    entry = await setup_entry(hass, ENTRY_DATA, title="My storage")
    assert get_agents(hass) == {f"{DOMAIN}.{entry.entry_id}": "My storage"}

    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert get_agents(hass) == {}


async def test_every_entry_has_its_own_agent(hass: HomeAssistant) -> None:
    """Two entries are two separate backup locations."""
    await setup_entry(hass, ENTRY_DATA, title="First")
    await setup_entry(hass, {**ENTRY_DATA, CONF_FOLDER: "other"}, title="Second")

    assert sorted(get_agents(hass).values()) == ["First", "Second"]


async def test_listener_can_be_removed(hass: HomeAssistant) -> None:
    """A removed listener is not called anymore, others stay registered."""
    entry = await setup_entry(hass, ENTRY_DATA)
    before = list(hass.data[DATA_BACKUP_AGENT_LISTENERS])
    listener = MagicMock()
    remove = async_register_backup_agents_listener(hass, listener=listener)

    await hass.config_entries.async_unload(entry.entry_id)
    listener.assert_called()

    listener.reset_mock()
    remove()
    await hass.config_entries.async_setup(entry.entry_id)

    listener.assert_not_called()
    assert hass.data[DATA_BACKUP_AGENT_LISTENERS] == before
