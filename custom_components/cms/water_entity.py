"""Room device settings backed by the integration options."""
from homeassistant.const import EntityCategory

from .entity import CMSEntity
from .room_water import water_controls


def controls(entry, domain, entity_class):
    runtime = entry.runtime_data
    return [
        entity_class(runtime, room, key)
        for room in runtime.rooms.values()
        for platform, key in water_controls(room)
        if platform == domain
    ]


class WaterSetting(CMSEntity):
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, runtime, room, key):
        super().__init__(runtime, room, key)
        self._attr_name = self.label
        self.entity_id = f"{self.domain}.{self._attr_unique_id}"

    @property
    def available(self):
        return not self.runtime.room_water.storage_error

    def set_value(self, value):
        self.runtime.room_water.configure(self.room, self.key, value)
