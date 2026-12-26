"""Constants for the SMB storage project."""

import logging
from typing import Final

DOMAIN: Final = "smb_storage"

CONF_SHARE: Final = "share"
CONF_FOLDER: Final = "folder"


LOGGER = logging.getLogger(__package__)
