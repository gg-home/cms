"""Enable or disable room cold water protection."""
from homeassistant.components.switch import SwitchEntity

from .water_entity import WaterSetting, controls


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities(controls(entry, "switch", WaterProtection))


class WaterProtection(WaterSetting, SwitchEntity):
    domain = "switch"
    label = "Cold water protection"

    @property
    def is_on(self):
        return self.room.get(self.key, False)

    async def async_turn_on(self, **kwargs):
        self.set_value(True)

    async def async_turn_off(self, **kwargs):
        self.set_value(False)
