"""Sensors for SMB Backup."""

from datetime import datetime
from typing import override

from homeassistant.components.backup import AgentBackup
from homeassistant.components.sensor import (
    RestoreSensor,
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfInformation
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import SMBBackupConfigEntry
from .client import SMBBackupError
from .const import DOMAIN, LOGGER, SIGNAL_HOST_REACHED

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SMBBackupConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensors of a config entry."""
    async_add_entities([FreeSpaceSensor(entry), LatestBackupSensor(entry)])


def parse_date(backup: AgentBackup) -> datetime | None:
    """Return the date of a backup, None if the metadata is damaged."""
    try:
        return dt_util.as_utc(datetime.fromisoformat(backup.date))
    except ValueError, TypeError, OverflowError:
        return None


class SMBBackupSensor(SensorEntity):
    """Sensor that is updated after every contact with the host."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, entry: SMBBackupConfigEntry) -> None:
        """Initialize the sensor."""
        self._attr_unique_id = f"{entry.entry_id}_{self.translation_key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            entry_type=DeviceEntryType.SERVICE,
        )
        self._entry = entry

    @override
    async def async_added_to_hass(self) -> None:
        """Update the value now and after every contact."""
        await super().async_added_to_hass()

        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                SIGNAL_HOST_REACHED.format(self._entry.entry_id),
                self._async_refresh,
            )
        )
        self._async_refresh()

    @callback
    def _async_refresh(self) -> None:
        """Update in the background, the start does not wait for the host."""
        self._entry.async_create_background_task(
            self.hass,
            self.async_update_ha_state(force_refresh=True),
            f"smb_backup {self.translation_key}",
        )


class FreeSpaceSensor(SMBBackupSensor, RestoreSensor):
    """Free space on the share, as of the last contact with the host."""

    _attr_translation_key = "free_space"
    _attr_device_class = SensorDeviceClass.DATA_SIZE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfInformation.BYTES
    _attr_suggested_unit_of_measurement = UnitOfInformation.GIBIBYTES
    _attr_suggested_display_precision = 1

    @override
    async def async_added_to_hass(self) -> None:
        """Restore the last value before the first update."""
        last = await self.async_get_last_sensor_data()

        if last is not None and last.native_value is not None:
            self._attr_native_value = last.native_value

        await super().async_added_to_hass()

    def update(self) -> None:
        """Query the free space, keep the last value if the host is off.

        Home Assistant runs this method in a worker thread.
        """
        try:
            self._attr_native_value = self._entry.runtime_data.client.free_space()
        except SMBBackupError as exc:
            LOGGER.debug(
                "%s: Could not read the free space: %s", self._entry.title, exc
            )
        else:
            LOGGER.debug(
                "%s: Free space is %s bytes",
                self._entry.title,
                self._attr_native_value,
            )


class LatestBackupSensor(SMBBackupSensor):
    """Date of the latest backup on the share, known while the host is off."""

    _attr_translation_key = "latest_backup"
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    async def async_update(self) -> None:
        """Read the latest date from the cache, None if there is no backup."""
        backups = self._entry.runtime_data.cache.backups or {}
        dates = [parse_date(backup) for backup in backups.values()]
        self._attr_native_value = max(
            (date for date in dates if date is not None), default=None
        )
