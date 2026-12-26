"""Config flow to configure the SMB Storage integration."""

from typing import Any, override

import probatio
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_HOST

from .const import (
    DOMAIN,
    LOGGER,
)

DATA_SCHEMA = probatio.Schema({probatio.Required(CONF_HOST): str})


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
                }
            )

            return self.async_create_entry(
                title=f"{user_input[CONF_HOST]}",
                data=user_input,
            )
        return self.async_show_form(
            step_id="user",
            data_schema=DATA_SCHEMA,
        )
