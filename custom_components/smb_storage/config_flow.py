"""Config flow to configure the SMB Storage integration."""

import re
from typing import Any, override

import probatio
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_HOST, CONF_MAC, CONF_PASSWORD, CONF_USERNAME
from homeassistant.helpers.device_registry import format_mac
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .client import (
    AccessDenied,
    CannotConnect,
    InvalidAuth,
    PathNotFound,
    SMBStorageClient,
    SMBStorageError,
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


def normalize_mac(mac: str) -> str:
    """Return normalized MAC address or raise ValueError if invalid."""
    mac_addr = format_mac(mac.strip())

    if re.fullmatch(r"([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}", mac_addr) is None:
        raise ValueError("Invalid MAC address")

    return mac_addr


class SMBFlowHandler(ConfigFlow, domain=DOMAIN):
    """Handle an SMB Storage config flow."""

    @override
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            LOGGER.debug("Source: %s", self.source)

            self._async_abort_entries_match(
                {
                    CONF_HOST: user_input[CONF_HOST],
                    CONF_SHARE: user_input[CONF_SHARE],
                    CONF_FOLDER: user_input[CONF_FOLDER],
                }
            )

            errors = await self._async_validate(user_input)

            if not errors:
                share = user_input[CONF_SHARE]
                folder = user_input[CONF_FOLDER]
                location = f"{share}/{folder}" if folder else share

                return self.async_create_entry(
                    title=f"{location}@{user_input[CONF_HOST]}",
                    data=user_input,
                )

        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(DATA_SCHEMA, user_input),
            errors=errors,
        )

    async def _async_validate(self, user_input: dict[str, Any]) -> dict[str, str]:
        """Normalize the MAC address, test the connection and return errors."""
        if mac := user_input.get(CONF_MAC):
            try:
                user_input[CONF_MAC] = normalize_mac(mac)
            except ValueError:
                return {CONF_MAC: "invalid_mac"}

        client = SMBStorageClient(
            host=user_input[CONF_HOST],
            username=user_input[CONF_USERNAME],
            password=user_input[CONF_PASSWORD],
            share=user_input[CONF_SHARE],
            folder=user_input[CONF_FOLDER],
        )
        try:
            await self.hass.async_add_executor_job(client.check)
        except CannotConnect:
            return {"base": "cannot_connect"}
        except InvalidAuth:
            return {"base": "invalid_auth"}
        except PathNotFound:
            return {"base": "path_not_found"}
        except AccessDenied:
            return {"base": "access_denied"}
        except SMBStorageError:
            LOGGER.exception("Unexpected error while testing the connection")
            return {"base": "unknown"}

        return {}
