"""Tests for the blueprint that users can import from the repository."""

import shutil
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import async_mock_service

from custom_components.smb_backup.const import SIGNAL_HOST_REACHED

from .common import ENTRY_DATA, setup_entry

BLUEPRINT = Path(__file__).parent.parent / "blueprints" / "low_free_space.yaml"
GIB = 1024**3
TITLE = "Backup share is almost full"
MESSAGE = r"\\nas\backup: only 15.5 GiB left."


@pytest.fixture(autouse=True)
def config_dir(hass: HomeAssistant, tmp_path: Path) -> None:
    """Use a configuration directory that contains the blueprint."""
    hass.config.config_dir = str(tmp_path)
    folder = tmp_path / "blueprints" / "automation"
    folder.mkdir(parents=True)
    shutil.copy(BLUEPRINT, folder)


async def run_automation(
    hass: HomeAssistant,
    mock_free_space: MagicMock,
    values: list[float],
    **inputs: Any,
) -> None:
    """Create an automation from the blueprint, then report values in GiB."""
    mock_free_space.return_value = 30 * GIB
    entry = await setup_entry(hass, ENTRY_DATA, title=r"\\nas\backup")
    await hass.async_block_till_done(wait_background_tasks=True)
    sensors = ["sensor.nas_backup_free_space"]
    blueprint = {"path": BLUEPRINT.name, "input": {"sensors": sensors, **inputs}}
    assert await async_setup_component(
        hass, "automation", {"automation": {"use_blueprint": blueprint}}
    )
    await hass.async_block_till_done()

    for value in values:
        mock_free_space.return_value = int(value * GIB)
        async_dispatcher_send(hass, SIGNAL_HOST_REACHED.format(entry.entry_id))
        await hass.async_block_till_done(wait_background_tasks=True)


@pytest.mark.parametrize(
    ("inputs", "values", "messages"),
    [
        ({}, [15.5, 14], [MESSAGE]),
        ({}, [20], []),
        ({"limit": 10}, [15.5], []),
    ],
)
async def test_notification_in_home_assistant(
    hass: HomeAssistant,
    mock_free_space: MagicMock,
    inputs: dict[str, Any],
    values: list[float],
    messages: list[str],
) -> None:
    """The notification is shown once, and only below the limit."""
    calls = async_mock_service(hass, "persistent_notification", "create")

    await run_automation(hass, mock_free_space, values, **inputs)

    assert [call.data["message"] for call in calls] == messages


async def test_notification_on_phones(
    hass: HomeAssistant, mock_free_space: MagicMock
) -> None:
    """The recipients replace the notification in Home Assistant."""
    persistent = async_mock_service(hass, "persistent_notification", "create")
    calls = async_mock_service(hass, "notify", "send_message")
    phones = ["notify.phone", "notify.tablet"]

    await run_automation(hass, mock_free_space, [15.5], recipients=phones)

    assert [call.data for call in calls] == [
        {"entity_id": phones, "title": TITLE, "message": MESSAGE}
    ]
    assert persistent == []


async def test_manual_run(hass: HomeAssistant, mock_free_space: MagicMock) -> None:
    """Users can try the automation out, the first sensor is shown."""
    calls = async_mock_service(hass, "persistent_notification", "create")
    await run_automation(hass, mock_free_space, [])

    await hass.services.async_call(
        "automation", "trigger", {"entity_id": "all"}, blocking=True
    )
    await hass.async_block_till_done()

    assert [call.data["message"] for call in calls] == [
        r"\\nas\backup: only 30.0 GiB left."
    ]


async def test_additional_actions(
    hass: HomeAssistant, mock_free_space: MagicMock
) -> None:
    """Additional actions run after the notification and can use the variables."""
    persistent = async_mock_service(hass, "persistent_notification", "create")
    calls = async_mock_service(hass, "test", "action")
    action = {"action": "test.action", "data": {"text": "{{ share }} {{ free_space }}"}}

    await run_automation(hass, mock_free_space, [15.5], actions=[action])

    assert [call.data["text"] for call in calls] == [r"\\nas\backup 15.5 GiB"]
    assert len(persistent) == 1
