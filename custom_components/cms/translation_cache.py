"""Refresh CMS translations when integration resources have been updated."""
import logging

from homeassistant.helpers import translation

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)


async def async_refresh_translations(hass):
    """Refresh only CMS using the public Core API, when supported.

    Older Home Assistant versions require a full restart to reload changed
    translation resources. Translation failures must not stop climate control.
    """
    invalidate = getattr(translation, "async_invalidate_translations", None)
    if invalidate is None:
        return
    try:
        invalidate(hass, {DOMAIN})
        await translation.async_load_integrations(hass, {DOMAIN})
    except Exception:
        _LOGGER.warning("Unable to refresh CMS translations; restart Home Assistant "
                        "if configuration labels are missing", exc_info=True)
