"""CMS room and aggregate sensors."""
from homeassistant.components.sensor import SensorEntity, SensorDeviceClass, SensorStateClass
from homeassistant.const import UnitOfTemperature, PERCENTAGE
from .entity import CMSEntity
from .model import sensor_keys, ROLES
from .const import HUB_KEYS, ACTIVITY_ID, DOMAIN, CIRCULATION_STATUS_ID
from homeassistant.helpers.device_registry import DeviceInfo, DeviceEntryType
from .circulation_diagnostics import circulation_diagnostics

async def async_setup_entry(hass, entry, async_add_entities):
    runtime = entry.runtime_data
    entities = ([ActivitySensor(runtime.activity)]
                + [CMSSensor(runtime, None, key) for key in HUB_KEYS]
                + [CMSSensor(runtime, room, key) for room in runtime.rooms.values()
                   for key in sensor_keys(room)])
    if "circuits" in runtime.circulation.settings:
        entities.append(CirculationStatusSensor(runtime.circulation))
    async_add_entities(entities)

class CMSSensor(CMSEntity, SensorEntity):
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, runtime, room, key):
        super().__init__(runtime, room, key)
        self.entity_id = "sensor." + self._attr_unique_id
        if key == "control_status":
            self._attr_state_class = None
            self._attr_icon = "mdi:thermostat"
        elif key == "heating_demand" or key.startswith("demand_"):
            self._attr_native_unit_of_measurement = PERCENTAGE
            self._attr_icon = "mdi:fire"
        else:
            self._attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
            if key not in ("temperature_error", "thermostat_offset"):
                self._attr_device_class = SensorDeviceClass.TEMPERATURE
            self._attr_suggested_display_precision = 2

    @property
    def native_value(self):
        if self.room is None:
            if self.key.startswith("demand_"):
                return self.runtime.model_values[self.key.removeprefix("demand_")]
            return {"heating_demand": self.runtime.global_value, "thermostat_offset": self.runtime.control_offset,
                    "thermostat_reference": self.runtime.control_reference, "thermostat_target": self.runtime.control_target,
                    "control_status": self.runtime.control_status}[self.key]
        return self.runtime.results[self.room["key"]][self.key]

    @property
    def available(self):
        return self.native_value is not None

    @property
    def extra_state_attributes(self):
        if self.room is None:
            return self._hub_attributes()
        return self._room_attributes()

    def _hub_attributes(self):
        if self.key == "heating_demand" or self.key.startswith("demand_"):
            return {
                "room_demands": self.runtime.room_demands,
                "configured_room_count": len(self.runtime.rooms),
                "available_room_count": len(self.runtime.room_demands),
                "active_model": self.runtime.hub["model"],
                "hybrid_max_weight": self.runtime.hub["hybrid_max_weight"],
            }
        return {
            "thermostat": self.runtime.hub["thermostat"],
            "control_enabled": self.runtime.hub["enabled"],
            "active_model": self.runtime.hub["model"],
            "control_status": self.runtime.control_status,
            "last_service_error": self.runtime.control_error,
        }

    def _room_attributes(self):
        room = self.room
        result = self.runtime.results[room["key"]]
        params = self.runtime.params[room["key"]]
        if self.key in ("air_temperature", "floor_temperature"):
            role = self.key.split("_")[0]
            return {"source_sensor": room[role], "measurement_type": ROLES[role]}
        if self.key == "room_temperature":
            attrs = {
                "available_sensor_count": result["available_sensor_count"],
                "total_weight": result["total_weight"],
                "temperature_source": (
                    "configured_sensors" if any(room.get(r) for r in ROLES)
                    else "climate_current_temperature"
                ),
                "area_id": room["area_id"],
            }
            for role, prefix in ROLES.items():
                if room.get(role):
                    label = "air" if role == "air" else "floor_surface"
                    attrs.update({label + "_temperature": result[role + "_temperature"], label + "_weight": params[prefix + "_weight"], label + "_offset": params[prefix + "_offset"]})
            return attrs
        attrs = {k: result[k] for k in ("target_temperature", "room_temperature")}
        if self.key == "heating_demand":
            attrs.update(temperature_error=result["temperature_error"], full_demand_temperature_error=params["full_demand_error"])
            for k in ("convector_water", "floor_mean_water"):
                if room.get(k):
                    attrs[k + "_temperature"] = result[k + "_temperature"]
        return attrs

class ActivitySensor(SensorEntity):
    _attr_should_poll = False
    _attr_has_entity_name = True
    _attr_unique_id = ACTIVITY_ID
    _attr_name = "Activity"
    _attr_icon = "mdi:timeline-text"
    _attr_device_info = DeviceInfo(identifiers={(DOMAIN, "hub")}, name="CMS", manufacturer="CMS",
                                   model="Climate Management System", entry_type=DeviceEntryType.SERVICE)
    entity_id = "sensor." + ACTIVITY_ID

    def __init__(self, activity):
        self.activity = activity

    @property
    def native_value(self):
        return (self.activity.latest or "Ready")[:255]

    @property
    def extra_state_attributes(self):
        return {"recent_activities": self.activity.history}

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(self.activity.subscribe(self.async_write_ha_state))


class CirculationStatusSensor(SensorEntity):
    """Describe the circulation controller without an ambiguous all-pumps boolean."""

    _attr_should_poll = False
    _attr_has_entity_name = True
    _attr_unique_id = CIRCULATION_STATUS_ID
    _attr_name = "Status"
    _attr_icon = "mdi:pump"
    _attr_device_info = DeviceInfo(identifiers={(DOMAIN, "circulation")}, name="CMS Circulation",
                                   manufacturer="CMS", entry_type=DeviceEntryType.SERVICE)
    entity_id = "sensor." + CIRCULATION_STATUS_ID

    def __init__(self, controller):
        self.controller = controller

    @property
    def native_value(self):
        return self.controller.status

    @property
    def extra_state_attributes(self):
        return circulation_diagnostics(self.controller)

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(self.controller.subscribe(self.async_write_ha_state))
