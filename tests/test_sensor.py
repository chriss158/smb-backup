"""Tests for the sensor that shows the free space."""

from unittest.mock import MagicMock, patch

import pytest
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

from custom_components.smb_backup.client import CannotConnect, SMBBackupError
from custom_components.smb_backup.const import DOMAIN, SIGNAL_HOST_REACHED

from .common import ENTRY_DATA, setup_entry

ENTITY_ID = "sensor.test_storage_free_space"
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


def get_state(hass: HomeAssistant, entity_id: str = ENTITY_ID) -> State:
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
    hass: HomeAssistant, mock_free_space: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    """Only the sensor of the same entry is updated."""
    first = await setup_sensor(hass, "First")
    await setup_sensor(hass, "Second")
    mock_free_space.return_value = GIB

    await signal_host_reached(hass, first)

    assert float(get_state(hass, "sensor.first_free_space").state) == 1
    assert float(get_state(hass, "sensor.second_free_space").state) == 20
    assert f"First: Free space is {GIB} bytes" in caplog.text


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
        {ATTR_ENTITY_ID: ENTITY_ID},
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
    assert "Test storage: Could not read the free space: Details" in caplog.text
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
                State(ENTITY_ID, "5"),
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

    entity = entity_registry.async_get(ENTITY_ID)
    assert entity is not None
    assert entity.unique_id == f"{entry.entry_id}_free_space"
    assert entity.entity_category is EntityCategory.DIAGNOSTIC

    assert entity.device_id is not None
    device = device_registry.async_get(entity.device_id)
    assert device is not None
    assert device.identifiers == {(DOMAIN, entry.entry_id)}
    assert device.name == "Test storage"
    assert device.entry_type is dr.DeviceEntryType.SERVICE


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
