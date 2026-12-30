"""Tests for the sensors that show the free space and the latest backup."""

import json
from unittest.mock import MagicMock, patch

import pytest
from homeassistant.components.backup import async_get_manager
from homeassistant.components.homeassistant import SERVICE_UPDATE_ENTITY
from homeassistant.components.sensor import (
    ATTR_STATE_CLASS,
    SensorDeviceClass,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import (
    ATTR_DEVICE_CLASS,
    ATTR_ENTITY_ID,
    ATTR_FRIENDLY_NAME,
    ATTR_UNIT_OF_MEASUREMENT,
    CONF_MAC,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    EntityCategory,
    UnitOfInformation,
)
from homeassistant.core import DOMAIN as HOMEASSISTANT_DOMAIN
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import (
    MockConfigEntry,
    mock_restore_cache_with_extra_data,
)

from custom_components.smb_backup.client import (
    CannotConnect,
    SMBBackupClient,
    SMBBackupError,
)
from custom_components.smb_backup.const import DOMAIN, SIGNAL_HOST_REACHED

from .common import BACKUP, ENTRY_DATA, setup_entry

FREE_SPACE = "sensor.test_storage_free_space"
LATEST_BACKUP = "sensor.test_storage_latest_backup"
GIB = 1024**3


async def setup_sensor(
    hass: HomeAssistant, title: str = "Test storage"
) -> MockConfigEntry:
    """Set up an entry and wait for the first query."""
    entry = await setup_entry(
        hass, {**ENTRY_DATA, CONF_MAC: "aa:bb:cc:dd:ee:ff"}, title
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    return entry


async def signal_host_reached(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Report a contact with the host and wait for the query."""
    async_dispatcher_send(hass, SIGNAL_HOST_REACHED.format(entry.entry_id))
    await hass.async_block_till_done(wait_background_tasks=True)


async def read_backups(
    hass: HomeAssistant, entry: MockConfigEntry, *dates: str | None
) -> None:
    """Read the list while the share contains backups with the given dates."""
    files = {
        f"file{number}": json.dumps({**BACKUP.as_dict(), "date": date}).encode()
        for number, date in enumerate(dates)
    }
    agent = async_get_manager(hass).backup_agents[f"{DOMAIN}.{entry.entry_id}"]
    with patch.object(SMBBackupClient, "read_metadata", return_value=files):
        await agent.async_list_backups()
        await hass.async_block_till_done(wait_background_tasks=True)


def get_state(hass: HomeAssistant, entity_id: str = FREE_SPACE) -> State:
    """Return the state of a sensor, which must exist."""
    state = hass.states.get(entity_id)
    assert state is not None
    return state


async def test_value_is_known_after_the_setup(hass: HomeAssistant) -> None:
    """The space is shown before the first backup."""
    await setup_sensor(hass)

    state = get_state(hass)
    assert float(state.state) == 20
    assert state.attributes[ATTR_UNIT_OF_MEASUREMENT] == UnitOfInformation.GIBIBYTES
    assert state.attributes[ATTR_DEVICE_CLASS] == SensorDeviceClass.DATA_SIZE
    assert state.attributes[ATTR_STATE_CLASS] == SensorStateClass.MEASUREMENT
    assert state.attributes[ATTR_FRIENDLY_NAME] == "Test storage Free space"


async def test_value_is_updated_after_contact_with_the_host(
    hass: HomeAssistant, mock_free_space: MagicMock
) -> None:
    """Only the sensor of the same entry is updated."""
    first = await setup_sensor(hass, "First")
    await setup_sensor(hass, "Second")
    mock_free_space.return_value = GIB

    await signal_host_reached(hass, first)

    assert float(get_state(hass, "sensor.first_free_space").state) == 1
    assert float(get_state(hass, "sensor.second_free_space").state) == 20


async def test_value_can_be_updated_with_an_action(
    hass: HomeAssistant, mock_free_space: MagicMock
) -> None:
    """Users can update the value more often with an automation."""
    assert await async_setup_component(hass, HOMEASSISTANT_DOMAIN, {})
    await setup_sensor(hass)
    mock_free_space.return_value = GIB

    await hass.services.async_call(
        HOMEASSISTANT_DOMAIN,
        SERVICE_UPDATE_ENTITY,
        {ATTR_ENTITY_ID: FREE_SPACE},
        blocking=True,
    )

    assert float(get_state(hass).state) == 1


@pytest.mark.parametrize("error", [CannotConnect("Details"), SMBBackupError("Details")])
async def test_last_value_is_kept_if_the_query_fails(
    hass: HomeAssistant,
    mock_free_space: MagicMock,
    caplog: pytest.LogCaptureFixture,
    error: SMBBackupError,
) -> None:
    """The host is not woken up, and the problem is only logged."""
    entry = await setup_sensor(hass)
    mock_free_space.side_effect = error

    with patch("custom_components.smb_backup.wol.send_magic_packet") as send:
        await signal_host_reached(hass, entry)

    assert float(get_state(hass).state) == 20
    assert "Details" in caplog.text
    send.assert_not_called()


async def test_value_is_unknown_if_the_host_was_never_reached(
    hass: HomeAssistant, mock_free_space: MagicMock
) -> None:
    """The setup succeeds even if the host is off."""
    mock_free_space.side_effect = CannotConnect("Off")

    entry = await setup_sensor(hass)

    assert entry.state is ConfigEntryState.LOADED
    assert get_state(hass).state == STATE_UNKNOWN


async def test_value_survives_a_restart(
    hass: HomeAssistant, mock_free_space: MagicMock
) -> None:
    """The last value is shown even if the host is off after the restart."""
    mock_free_space.side_effect = CannotConnect("Off")
    mock_restore_cache_with_extra_data(
        hass,
        [
            (
                State(FREE_SPACE, "5"),
                {
                    "native_value": 5 * GIB,
                    "native_unit_of_measurement": UnitOfInformation.BYTES,
                },
            )
        ],
    )

    await setup_sensor(hass)

    assert float(get_state(hass).state) == 5


async def test_sensor_belongs_to_a_device(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    device_registry: dr.DeviceRegistry,
) -> None:
    """The device is named after the entry and does not depend on its title."""
    entry = await setup_sensor(hass)

    entity = entity_registry.async_get(FREE_SPACE)
    assert entity is not None
    assert entity.unique_id == f"{entry.entry_id}_free_space"
    assert entity.entity_category is EntityCategory.DIAGNOSTIC

    assert entity.device_id is not None
    device = device_registry.async_get(entity.device_id)
    assert isinstance(device, dr.DeviceEntry)
    assert device.identifiers == {(DOMAIN, entry.entry_id)}
    assert device.name == "Test storage"
    assert device.entry_type is dr.DeviceEntryType.SERVICE


@pytest.mark.usefixtures("setup_backup")
@pytest.mark.parametrize(
    ("dates", "expected"),
    [
        pytest.param([], STATE_UNKNOWN, id="no-backups"),
        pytest.param(
            # The first one is later, although its text is smaller
            ["2026-12-27T01:00:00-05:00", "2026-12-27T03:00:00+01:00"],
            "2026-12-27T06:00:00+00:00",
            id="different-time-zones",
        ),
        pytest.param(
            [
                "2026-12-27T03:00:00+01:00",
                "2026-13-01T03:00:00+01:00",
                "0001-01-01T00:00:00+14:00",
                "broken",
                None,
            ],
            "2026-12-27T02:00:00+00:00",
            id="invalid-dates-are-ignored",
        ),
        pytest.param(["broken"], STATE_UNKNOWN, id="only-invalid-dates"),
    ],
)
async def test_latest_backup_is_shown(
    hass: HomeAssistant, dates: list[str | None], expected: str
) -> None:
    """The date is updated together with the list of backups."""
    entry = await setup_sensor(hass)
    state = get_state(hass, LATEST_BACKUP)
    assert state.state == STATE_UNKNOWN
    assert state.attributes[ATTR_DEVICE_CLASS] == SensorDeviceClass.TIMESTAMP

    await read_backups(hass, entry, *dates)

    assert get_state(hass, LATEST_BACKUP).state == expected


@pytest.mark.usefixtures("setup_backup")
async def test_latest_backup_is_known_after_a_restart(
    hass: HomeAssistant, mock_free_space: MagicMock
) -> None:
    """The date comes from the cached list, the host may be off."""
    entry = await setup_sensor(hass)
    await read_backups(hass, entry, BACKUP.date)
    mock_free_space.side_effect = CannotConnect("Off")

    assert await hass.config_entries.async_reload(entry.entry_id)

    assert get_state(hass, LATEST_BACKUP).state == "2026-12-27T02:00:00+00:00"


async def test_sensor_is_unloaded_with_the_entry(
    hass: HomeAssistant, mock_free_space: MagicMock
) -> None:
    """The sensor no longer listens after unloading the entry."""
    entry = await setup_sensor(hass)
    assert await hass.config_entries.async_unload(entry.entry_id)
    mock_free_space.reset_mock()

    await signal_host_reached(hass, entry)

    assert entry.state is ConfigEntryState.NOT_LOADED
    assert get_state(hass).state == STATE_UNAVAILABLE
    mock_free_space.assert_not_called()
