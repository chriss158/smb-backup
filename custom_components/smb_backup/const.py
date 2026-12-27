"""Constants for SMB Backup."""

import logging
from collections.abc import Callable
from typing import Final

from homeassistant.util.hass_dict import HassKey
from homeassistant.util.signal_type import SignalTypeFormat

DOMAIN: Final = "smb_backup"

CONF_SHARE: Final = "share"
CONF_FOLDER: Final = "folder"

LOGGER = logging.getLogger(__package__)

DATA_BACKUP_AGENT_LISTENERS: HassKey[list[Callable[[], None]]] = HassKey(
    f"{DOMAIN}.backup_agent_listeners"
)

# Sent with the entry ID after the host answered, carries no data
SIGNAL_HOST_REACHED: SignalTypeFormat[()] = SignalTypeFormat(
    f"{DOMAIN}_host_reached_{{}}"
)
