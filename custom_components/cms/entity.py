"""Shared entity behavior."""
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.device_registry import DeviceInfo, DeviceEntryType
from homeassistant.helpers import area_registry as ar
from .const import DOMAIN, uid, hub_uid

class CMSEntity(Entity):
    _attr_should_poll = False
    _attr_has_entity_name = True

    def __init__(self, runtime, room, key):
        self.runtime = runtime
        self.room = room
        self.key = key
        if room is None:
            self._attr_unique_id = hub_uid(key)
            self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, "hub")}, name="CMS", manufacturer="CMS", model="Climate Management System", entry_type=DeviceEntryType.SERVICE)
        else:
            self._attr_unique_id = uid(room, key)
            area = ar.async_get(runtime.hass).async_get_area(room["area_id"])
            self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, "room:" + room["key"])}, name="CMS " + room["name"], manufacturer="CMS", model="Room controller", suggested_area=area.name if area else None, entry_type=DeviceEntryType.SERVICE)
        self._attr_name = key.replace("_", " ").title()

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(self.runtime.subscribe(self.async_write_ha_state))
