"""Independent blocker sensors and aggregate circulation permission."""
from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.helpers.device_registry import DeviceInfo, DeviceEntryType
from .const import DOMAIN, CIRCULATION_KEYS, circuit_uid


async def async_setup_entry(hass, entry, async_add_entities):
    controller = entry.runtime_data.circulation
    async_add_entities([CirculationSensor(controller, key) for key in CIRCULATION_KEYS]
                       + [CircuitPermission(controller, pump)
                          for pump in getattr(controller, "circuits", {})])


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
        # Keep the retired entity ID for dashboards/automations; it can no longer block.
        if self.key == "block_low_demand":
            return False
        return (self.controller.allowed if self.key == "allowed" else
                self.controller.blockers[self.key.removeprefix("block_")])

    @property
    def available(self):
        return self.is_on is not None

    @property
    def extra_state_attributes(self):
        c = self.controller
        if self.key == "block_low_demand":
            return {"deprecated": True, "reason": "Low demand protection removed; use cold water protection"}
        if self.key != "allowed":
            return {}
        return {"active_blockers": [k for k, v in c.blockers.items() if v is True],
                "unknown_blockers": [k for k, v in c.blockers.items() if v is None],
                "control_enabled": c.settings["enabled"], "status": c.status,
                "saved_pumps": c.snapshot, "snapshot_pumps": c.snapshot_pumps,
                "water_temperature": c.water,
                "last_error": c.error,
                "circuits": getattr(c, "details", {})}

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(self.controller.subscribe(self.async_write_ha_state))

class CircuitPermission(BinarySensorEntity):
    """Permission and diagnostic state of an individual secondary pump."""
    _attr_should_poll = False
    _attr_has_entity_name = True
    _attr_name = "Circulation Allowed"

    def __init__(self, controller, pump):
        self.controller = controller
        self.pump = pump
        self._attr_unique_id = circuit_uid(pump)
        self.entity_id = "binary_sensor." + self._attr_unique_id
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, "circuit:" + pump)},
            name="CMS " + controller.circuits[pump]["name"],
            manufacturer="CMS", entry_type=DeviceEntryType.SERVICE)

    @property
    def is_on(self):
        return self.controller.details[self.pump]["allowed"]

    @property
    def available(self):
        return self.is_on is not None

    @property
    def extra_state_attributes(self):
        return dict(self.controller.details[self.pump])

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(self.controller.subscribe(self.async_write_ha_state))
