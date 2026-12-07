"""CMS significant outcomes, with the same Logbook pattern as EMS."""
from datetime import datetime, timezone
import logging

_LOGGER = logging.getLogger(__name__)


class Activity:
    def __init__(self, hass):
        self.hass = hass
        self.latest = None
        self.history = []
        self._last = {}
        self.listeners = set()

    def subscribe(self, listener):
        self.listeners.add(listener)
        return lambda: self.listeners.discard(listener)

    def publish(self, message, *, key=None, value=None):
        """Suppress repeated decisions and never interrupt equipment control."""
        if key is not None and key in self._last and self._last[key] == value:
            return
        if key is not None:
            self._last[key] = value
        self.latest = message
        self.history = ([{"timestamp": datetime.now(timezone.utc).isoformat(),
                          "message": message}] + self.history)[:30]
        _LOGGER.info("%s", message)
        try:
            if hasattr(self.hass, "bus"):
                from homeassistant.components.logbook import async_log_entry
                from homeassistant.helpers import entity_registry as er
                entity_id = (er.async_get(self.hass).async_get_entity_id(
                    "sensor", "cms", "cms_activity") or "sensor.cms_activity")
                async_log_entry(self.hass, "CMS Activity", message, entity_id=entity_id)
        except Exception:
            _LOGGER.exception("Unable to publish CMS Logbook entry")
        for listener in tuple(self.listeners):
            try:
                listener()
            except Exception:
                _LOGGER.exception("Unable to refresh CMS activity entity")
