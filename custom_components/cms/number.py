"""Persistent native CMS tuning controls."""
from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import EntityCategory
from .entity import CMSEntity
from .model import PARAMETERS, parameter_keys
from .water_entity import WaterSetting, controls
from .room_water import DEFAULT_MINIMUM

async def async_setup_entry(hass, entry, async_add_entities):
    runtime = entry.runtime_data
    async_add_entities([CMSNumber(runtime, room, key) for room in runtime.rooms.values() for key in parameter_keys(room)])
    async_add_entities(controls(entry, "number", WaterMinimum))

class CMSNumber(CMSEntity, NumberEntity):
    _attr_mode = NumberMode.BOX
    _attr_entity_category = EntityCategory.CONFIG
    _attr_native_step = 0.1

    def __init__(self, runtime, room, key):
        super().__init__(runtime, room, key)
        self.entity_id = "number." + self._attr_unique_id
        self._attr_native_min_value, self._attr_native_max_value, _, self._attr_native_unit_of_measurement = PARAMETERS[key]

    @property
    def native_value(self):
        return self.runtime.params[self.room["key"]][self.key]

    async def async_set_native_value(self, value):
        await self.runtime.async_set_parameter(self.room["key"], self.key, value)


class WaterMinimum(WaterSetting, NumberEntity):
    domain = "number"
    label = "Minimum water temperature"
    _attr_mode = NumberMode.BOX
    _attr_native_min_value = 0
    _attr_native_max_value = 60
    _attr_native_step = 0.5
    _attr_native_unit_of_measurement = "°C"

    @property
    def native_value(self):
        return self.room.get(self.key, DEFAULT_MINIMUM)

    async def async_set_native_value(self, value):
        self.set_value(value)
