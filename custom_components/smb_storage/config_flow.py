"""Config flow to configure the SMB Storage integration."""

import re
from collections.abc import Mapping
from ipaddress import IPv4Address
from typing import Any, override

import probatio
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult
from homeassistant.const import (
    CONF_BROADCAST_ADDRESS,
    CONF_HOST,
    CONF_MAC,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_USERNAME,
)
from homeassistant.data_entry_flow import section
from homeassistant.helpers.device_registry import format_mac
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from . import create_client
from .cache import BackupCache
from .client import (
    AccessDenied,
    CannotConnect,
    InvalidAuth,
    PathNotFound,
    SMBStorageError,
)
from .const import (
    CONF_FOLDER,
    CONF_SHARE,
    DOMAIN,
    LOGGER,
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

# Client errors and the keys of their messages in the translation files
CONNECTION_ERRORS: dict[type[SMBStorageError], str] = {
    CannotConnect: "cannot_connect",
    InvalidAuth: "invalid_auth",
    PathNotFound: "path_not_found",
    AccessDenied: "access_denied",
}


def generate_title(data: Mapping[str, Any]) -> str:
    r"""Return the path \\host\share\folder, used as the default title."""
    host = data[CONF_HOST]
    share = data[CONF_SHARE]
    folder = data[CONF_FOLDER]
    return rf"\\{host}\{share}" + (rf"\{folder}" if folder else "")


def normalize_mac(mac: str) -> str:
    """Return normalized MAC address or raise ValueError if invalid."""
    mac_addr = format_mac(mac.strip())

    if re.fullmatch(r"([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}", mac_addr) is None:
        raise ValueError("Invalid MAC address")

    return mac_addr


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


class SMBFlowHandler(ConfigFlow, domain=DOMAIN):
    """Handle an SMB Storage config flow."""

    # Home Assistant calls a step without input to open the form, and again with
    # the input each time the form is submitted.

    @override
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Create a new entry."""
        errors: dict[str, str] = {}

        if user_input is not None:
            user_input = flatten_sections(user_input)
            errors = await self._async_validate(user_input)
            if not errors:
                return self.async_create_entry(
                    title=generate_title(user_input), data=user_input
                )

        return self._show_settings_form("user", user_input, errors)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the settings of an existing entry."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}

        if user_input is not None:
            user_input = flatten_sections(user_input)
            errors = await self._async_validate(user_input)
            if not errors:
                return await self._async_update_entry(entry, user_input)

        # Start with the current settings, but do not send the password to the browser
        current = {
            key: value for key, value in entry.data.items() if key != CONF_PASSWORD
        }
        return self._show_settings_form("reconfigure", user_input or current, errors)

    async def _async_update_entry(
        self, entry: ConfigEntry, user_input: dict[str, Any]
    ) -> ConfigFlowResult:
        """Replace the settings of an entry and reload it."""
        title = entry.title
        old_path = generate_title(entry.data)
        new_path = generate_title(user_input)

        if new_path != old_path:
            # The cached backups belong to the old folder
            await BackupCache(self.hass, entry.entry_id).async_remove()
            # Keep the title if the user has changed it
            if title == old_path:
                title = new_path

        # Replace all data, otherwise a removed MAC address would be kept
        return self.async_update_reload_and_abort(entry, title=title, data=user_input)

    def _show_settings_form(
        self, step_id: str, suggested: dict[str, Any] | None, errors: dict[str, str]
    ) -> ConfigFlowResult:
        """Show the form with all settings, filled with the suggested values."""
        if suggested is not None:
            suggested = nest_sections(suggested)

        schema = self.add_suggested_values_to_schema(DATA_SCHEMA, suggested)

        # Open the sections with errors, so that the user can correct them
        for key, value in schema.schema.items():
            if isinstance(value, section) and key in errors:
                value.options = {"collapsed": False}

        return self.async_show_form(
            step_id=step_id,
            data_schema=schema,
            errors=errors,
        )

    async def _async_validate(self, user_input: dict[str, Any]) -> dict[str, str]:
        """Normalize the input in place, test the connection and return errors.

        Aborts the flow if another entry already uses the same folder.
        """
        LOGGER.debug("Validating input, source: %s", self.source)

        # The entry that is being reconfigured is ignored by this check
        self._async_abort_entries_match(
            {key: user_input[key] for key in (CONF_HOST, CONF_SHARE, CONF_FOLDER)}
        )

        # Home Assistant does not show errors of fields inside a section,
        # so they are reported for the section itself
        if mac := user_input.get(CONF_MAC):
            try:
                user_input[CONF_MAC] = normalize_mac(mac)
            except ValueError:
                return {SECTION_WAKE_ON_LAN: "invalid_mac"}

        try:
            user_input[CONF_BROADCAST_ADDRESS] = str(
                IPv4Address(user_input[CONF_BROADCAST_ADDRESS].strip())
            )
        except ValueError:
            return {SECTION_WAKE_ON_LAN: "invalid_broadcast_address"}

        return await self._async_test_connection(user_input)

    async def _async_test_connection(self, data: Mapping[str, Any]) -> dict[str, str]:
        """Check that the folder is writable and return errors."""
        client = create_client(data)
        try:
            await self.hass.async_add_executor_job(client.check)
        except SMBStorageError as exc:
            LOGGER.debug("Connection error: %s", exc)
            for error_type, error_str in CONNECTION_ERRORS.items():
                if isinstance(exc, error_type):
                    return {"base": error_str}
            LOGGER.exception("Unexpected error while testing the connection")
            return {"base": "unknown"}

        return {}

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start the dialog after the host rejected the login."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for new credentials."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = await self._async_test_connection({**entry.data, **user_input})
            if not errors:
                return self.async_update_reload_and_abort(
                    entry, data_updates=user_input
                )

        suggested = {
            CONF_USERNAME: user_input[CONF_USERNAME]
            if user_input
            else entry.data[CONF_USERNAME]
        }
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=self.add_suggested_values_to_schema(REAUTH_SCHEMA, suggested),
            errors=errors,
        )
