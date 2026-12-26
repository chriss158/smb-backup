"""Constants for the SMB storage project."""

import logging
from collections.abc import Callable
from typing import Final

from homeassistant.util.hass_dict import HassKey

DOMAIN: Final = "smb_storage"

CONF_SHARE: Final = "share"
CONF_FOLDER: Final = "folder"


LOGGER = logging.getLogger(__package__)

DATA_BACKUP_AGENT_LISTENERS: HassKey[list[Callable[[], None]]] = HassKey(
    f"{DOMAIN}.backup_agent_listeners"
)
