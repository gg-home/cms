"""Select the room sensor used for cold water protection."""
from homeassistant.components.select import SelectEntity

from .room_water import water_sources
from .water_entity import WaterSetting, controls


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities(controls(entry, "select", WaterSource))


class WaterSource(WaterSetting, SelectEntity):
    domain = "select"
    label = "Cold water protection sensor"

    @property
    def options(self):
        return water_sources(self.room)

    @property
    def current_option(self):
        return self.room.get(self.key, self.options[0])

    async def async_select_option(self, option):
        self.set_value(option)
