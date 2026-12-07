"""Independent blocker sensors and aggregate circulation permission."""
from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.helpers.device_registry import DeviceInfo, DeviceEntryType
from .const import DOMAIN, CIRCULATION_KEYS


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([CirculationSensor(entry.runtime_data.circulation, key)
                        for key in CIRCULATION_KEYS])


class CirculationSensor(BinarySensorEntity):
    _attr_should_poll = False
    _attr_has_entity_name = True
    _attr_device_info = DeviceInfo(identifiers={(DOMAIN, "circulation")}, name="CMS Circulation",
                                   manufacturer="CMS", entry_type=DeviceEntryType.SERVICE)

    def __init__(self, controller, key):
        self.controller = controller
        self.key = key
        self._attr_unique_id = "cms_circulation_" + key
        self.entity_id = "binary_sensor." + self._attr_unique_id
        self._attr_name = key.replace("_", " ").title()

    @property
    def is_on(self):
        return (self.controller.allowed if self.key == "allowed" else
                self.controller.blockers[self.key.removeprefix("block_")])

    @property
    def available(self):
        return self.is_on is not None

    @property
    def extra_state_attributes(self):
        c = self.controller
        if self.key != "allowed":
            return {}
        return {"active_blockers": [k for k, v in c.blockers.items() if v is True],
                "unknown_blockers": [k for k, v in c.blockers.items() if v is None],
                "control_enabled": c.settings["enabled"], "status": c.status,
                "saved_pumps": c.snapshot, "snapshot_pumps": c.snapshot_pumps,
                "water_temperature": c.water,
                "last_error": c.error}

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(self.controller.subscribe(self.async_write_ha_state))
