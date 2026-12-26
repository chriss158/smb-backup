"""Integration for SMB Storage."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant

from .const import (
    DOMAIN,
    LOGGER,
)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up SMB Storage from a config entry."""
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload SMB Storage config entry."""
    LOGGER.debug(
        "Unloading %s integration for host %s",
        DOMAIN,
        entry.data[CONF_HOST],
    )
    return True
