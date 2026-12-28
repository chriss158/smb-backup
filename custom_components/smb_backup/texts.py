"""Texts from the translation files in the language of Home Assistant."""

from datetime import datetime

from homeassistant.core import HomeAssistant
from homeassistant.helpers.translation import async_get_translations

from .const import DOMAIN


async def async_get_text(
    hass: HomeAssistant, key: str, **placeholders: str | datetime
) -> str:
    """Return a text in the language of Home Assistant."""

    texts = await async_get_translations(
        hass, hass.config.language, key.split(".")[0], {DOMAIN}
    )
    text = texts[f"component.{DOMAIN}.{key}"]
    return text.format(**placeholders)
