"""Tests for the cached backup list."""

import json
from dataclasses import replace
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.components.backup import AddonInfo, Folder
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from custom_components.smb_backup.cache import BackupCache
from custom_components.smb_backup.const import DOMAIN

from .common import BACKUP, ENTRY_DATA, get_warnings, setup_entry


async def test_nothing_is_known_at_first(hass: HomeAssistant) -> None:
    """An unknown list differs from an empty one."""
    cache = BackupCache(hass, "test")
    await cache.async_load()
    assert cache.backups is None

    await cache.async_update({})
    restarted = BackupCache(hass, "test")
    await restarted.async_load()
    assert restarted.backups == {}


async def test_backups_survive_a_restart(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    """All details of a backup are restored from the JSON file."""
    backup = replace(
        BACKUP,
        addons=[AddonInfo(name="Test", slug="test", version="1.0")],
        folders=[Folder.SHARE],
    )
    await BackupCache(hass, "test").async_update({"file": backup})
    key = f"{DOMAIN}.test"
    hass_storage[key] = json.loads(json.dumps(hass_storage[key]))

    restarted = BackupCache(hass, "test")
    await restarted.async_load()

    assert restarted.backups == {"file": backup}


async def test_unreadable_list_does_not_prevent_the_setup(
    hass: HomeAssistant, hass_storage: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    """The list is unknown, for example if Home Assistant changed the format."""
    key = f"{DOMAIN}.test"
    hass_storage[key] = {"version": 1, "key": key, "data": {"file": {"name": "Old"}}}
    cache = BackupCache(hass, "test")

    await cache.async_load()

    assert cache.backups is None
    (warning,) = get_warnings(caplog)
    assert key in warning


async def test_unchanged_list_is_not_written(hass: HomeAssistant) -> None:
    """The file is only written if something changed."""
    cache = BackupCache(hass, "test")

    with patch.object(Store, "async_save") as save:
        await cache.async_update({"file": BACKUP})
        await cache.async_update({"file": BACKUP})
        save.assert_awaited_once()

        await cache.async_update({})
        assert save.await_count == 2


async def test_file_is_kept_until_the_entry_is_removed(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    """Reloading keeps the list, removing the entry deletes the file."""
    entry = await setup_entry(hass, ENTRY_DATA)
    await entry.runtime_data.cache.async_update({"file": BACKUP})

    await hass.config_entries.async_reload(entry.entry_id)
    assert entry.runtime_data.cache.backups == {"file": BACKUP}

    await hass.config_entries.async_remove(entry.entry_id)
    assert f"{DOMAIN}.{entry.entry_id}" not in hass_storage
