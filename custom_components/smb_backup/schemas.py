"""Form of the config flow, some settings are grouped in sections."""

from collections.abc import Mapping
from typing import Any

import probatio
from homeassistant.const import (
    CONF_BROADCAST_ADDRESS,
    CONF_HOST,
    CONF_MAC,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_USERNAME,
)
from homeassistant.data_entry_flow import section
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .const import (
    CONF_FOLDER,
    CONF_SHARE,
)
from .wol import DEFAULT_BROADCAST_ADDRESS

SECTION_WAKE_ON_LAN = "wake_on_lan"
SECTION_ADVANCED = "advanced"

SECTIONS = {
    SECTION_WAKE_ON_LAN: (CONF_MAC, CONF_BROADCAST_ADDRESS),
    SECTION_ADVANCED: (CONF_PORT,),
}

REAUTH_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_USERNAME): str,
        probatio.Required(CONF_PASSWORD): TextSelector(
            config=TextSelectorConfig(type=TextSelectorType.PASSWORD)
        ),
    }
)

DATA_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_HOST): str,
        probatio.Required(CONF_SHARE): str,
        probatio.Optional(CONF_FOLDER, default=""): str,
        probatio.Required(CONF_USERNAME): str,
        probatio.Required(CONF_PASSWORD): TextSelector(
            config=TextSelectorConfig(type=TextSelectorType.PASSWORD)
        ),
        probatio.Required(SECTION_WAKE_ON_LAN): section(
            probatio.Schema(
                {
                    probatio.Optional(CONF_MAC): str,
                    probatio.Optional(
                        CONF_BROADCAST_ADDRESS, default=DEFAULT_BROADCAST_ADDRESS
                    ): str,
                }
            ),
            {"collapsed": True},
        ),
        probatio.Required(SECTION_ADVANCED): section(
            probatio.Schema(
                {
                    probatio.Required(CONF_PORT, default=445): int,
                }
            ),
            {"collapsed": True},
        ),
    }
)


def flatten_sections(user_input: Mapping[str, Any]) -> dict[str, Any]:
    """Move the settings out of their form sections."""
    data = dict(user_input)
    for name in SECTIONS:
        values = data.pop(name, {})
        data.update(values)
    return data


def nest_sections(data: Mapping[str, Any]) -> dict[str, Any]:
    """Move the settings into their form sections."""
    nested = dict(data)
    for name, keys in SECTIONS.items():
        values = {}
        for key in keys:
            if key in nested:
                values[key] = nested.pop(key)
        nested[name] = values
    return nested
