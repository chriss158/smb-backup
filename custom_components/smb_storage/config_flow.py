"""Config flow to configure the SMB Storage integration."""

from typing import Any, override

import probatio
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_HOST, CONF_MAC, CONF_PASSWORD, CONF_USERNAME
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .const import (
    CONF_FOLDER,
    CONF_SHARE,
    DOMAIN,
    LOGGER,
)

DATA_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_HOST): str,
        probatio.Required(CONF_USERNAME): str,
        probatio.Required(CONF_PASSWORD): TextSelector(
            config=TextSelectorConfig(type=TextSelectorType.PASSWORD)
        ),
        probatio.Required(CONF_SHARE): str,
        probatio.Optional(CONF_FOLDER, default=""): str,
        probatio.Optional(CONF_MAC): str,
    }
)


class SMBFlowHandler(ConfigFlow, domain=DOMAIN):
    """Handle an SMB Storage config flow."""

    @override
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            LOGGER.debug("Source: %s", self.source)

            self._async_abort_entries_match(
                {
                    CONF_HOST: user_input[CONF_HOST],
                    CONF_SHARE: user_input[CONF_SHARE],
                    CONF_FOLDER: user_input[CONF_FOLDER],
                }
            )

            share = user_input[CONF_SHARE]
            folder = user_input[CONF_FOLDER]
            location = f"{share}/{folder}" if folder else share

            return self.async_create_entry(
                title=f"{location}@{user_input[CONF_HOST]}",
                data=user_input,
            )
        return self.async_show_form(
            step_id="user",
            data_schema=DATA_SCHEMA,
        )
