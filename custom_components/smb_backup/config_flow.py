"""Config flow to configure the SMB Backup integration."""

import re
from collections.abc import Mapping
from ipaddress import IPv4Address
from typing import Any, override

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult
from homeassistant.const import (
    CONF_BROADCAST_ADDRESS,
    CONF_HOST,
    CONF_MAC,
    CONF_PASSWORD,
    CONF_USERNAME,
)
from homeassistant.data_entry_flow import section
from homeassistant.helpers.device_registry import format_mac

from . import create_client
from .cache import BackupCache
from .client import (
    SMBBackupError,
)
from .const import (
    CONF_FOLDER,
    CONF_SHARE,
    DOMAIN,
    LOGGER,
)
from .schemas import (
    DATA_SCHEMA,
    REAUTH_SCHEMA,
    SECTION_WAKE_ON_LAN,
    flatten_sections,
    nest_sections,
)


def generate_title(data: Mapping[str, Any]) -> str:
    """Return the path as host/share or host/share/folder."""
    host = data[CONF_HOST]
    share = data[CONF_SHARE]
    folder = data.get(CONF_FOLDER, "")
    return f"{host}/{share}" + (f"/{folder}" if folder else "")


def normalize_mac(mac: str) -> str:
    """Return normalized MAC address or raise ValueError if invalid."""
    mac_addr = format_mac(mac.strip())

    if re.fullmatch(r"([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}", mac_addr) is None:
        raise ValueError("Invalid MAC address")

    return mac_addr


class SMBFlowHandler(ConfigFlow, domain=DOMAIN):
    """Handle an SMB Backup config flow."""

    # region Steps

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

    # endregion

    # region Helpers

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
        LOGGER.debug("Testing the connection, source: %s", self.source)
        client = create_client(data)
        try:
            await self.hass.async_add_executor_job(client.check)
        except SMBBackupError as exc:
            LOGGER.debug("Connection error: %s", exc)
            if exc.translation_key == "unknown":
                LOGGER.exception("Unexpected error while testing the connection")
            return {"base": exc.translation_key}

        return {}

    # endregion
