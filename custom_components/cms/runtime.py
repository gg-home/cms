"""Event-driven room calculations and durable parameter storage."""
import asyncio
import logging
from datetime import timedelta
from copy import deepcopy

from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.exceptions import HomeAssistantError

from .const import DOMAIN, uid
from .activity import Activity
from .demand_models import calculate_models
from .control import settings_from, recommendation, validate

from .model import ROLES, PARAMETERS, parameter_keys, parameter_value, temperature, calculate, numeric

_LOGGER = logging.getLogger(__name__)

class Runtime:
    def __init__(self, hass, entry):
        self.hass = hass
        self.entry = entry
        self.rooms = {r["key"]: dict(r) for r in entry.options.get("rooms", [])}
        self.store = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.parameters")
        self.hub = settings_from(entry.options)
        self.activity = Activity(hass)
        self.control_unsubscribe = None
        self.control_task = None
        self.control_error = None
        self.saved_targets = {}
        self.params = {}
        self.results = {}
        self.listeners = set()
        self.lock = asyncio.Lock()
        self.unsubscribe = None

    async def async_start(self):
        stored = await self.store.async_load() or {}
        for key, room in self.rooms.items():
            stored_params = stored.get(key, {})
            initial_params = room.get("initial", {})
            self.params[key] = {
                param: parameter_value(
                    param, stored_params.get(param, initial_params.get(param))
                )
                for param in parameter_keys(room)
            }
        # Prune settings for removed rooms and persist initial values (including those from older releases).
        if stored != self.params:
            await self.store.async_save(self.params)
        sources = self._source_entities()
        if sources:
            self.unsubscribe = async_track_state_change_event(
                self.hass, sources, self._source_changed
            )
        self.refresh()

    def _source_entities(self):
        """Return every configured source, including diagnostic water sensors."""
        sources = {
            room[key]
            for room in self.rooms.values()
            for key in ("climate", "air", "floor", "convector_water", "floor_mean_water")
            if room.get(key)
        }
        if self.hub["thermostat"]:
            sources.add(self.hub["thermostat"])
        return sources

    @callback
    def start_control(self):
        # No service calls before entity platforms are ready. Re-evaluate once
        # per configured interval, including after transient errors or unacknowledged writes.
        if self.hub["enabled"] and not validate(self.hub):
            interval = timedelta(minutes=float(self.hub['sync_interval_minutes']))
            self.control_unsubscribe = async_track_time_interval(self.hass, self._control_tick, interval)
            self._control_tick(None)

    @callback
    def _control_tick(self, now):
        if self.control_task is None or self.control_task.done():
            self.control_task = self.hass.async_create_task(self.async_apply_control())

    async def async_apply_control(self):
        self.refresh()
        if self.control_status != "pending":
            return
        target, offset = self.control_target, self.control_offset
        try:
            async with asyncio.timeout(30):
                await self.hass.services.async_call("climate", "set_temperature", {
                    "entity_id": self.hub["thermostat"], "temperature": target,
                }, blocking=True)
        except Exception as err:
            self.control_error = str(err)
            _LOGGER.warning("CMS thermostat setpoint request failed: %s", err)
            self.activity.publish(f"Heat pump setpoint request failed: {err}", key="heat_pump_error", value=str(err))
        else:
            self.control_error = None
            self.activity.publish(f"Heat pump setpoint requested: {target}°C (offset {offset:+g}°C)",
                                  key="heat_pump_target", value=(target, offset))
        self.refresh()

    async def async_stop_control(self):
        if self.control_unsubscribe:
            self.control_unsubscribe()
            self.control_unsubscribe = None
        if self.control_task and not self.control_task.done():
            await self.control_task

    @callback
    def stop(self):
        if self.control_unsubscribe:
            self.control_unsubscribe()
            self.control_unsubscribe = None
        if self.unsubscribe:
            self.unsubscribe()
            self.unsubscribe = None

    @callback
    def subscribe(self, listener):
        self.listeners.add(listener)
        return lambda: self.listeners.discard(listener)

    @callback
    def _source_changed(self, event):
        self.refresh()

    def read_sensor(self, entity_id):
        state = self.hass.states.get(entity_id) if entity_id else None
        return temperature(state.state, state.attributes.get("unit_of_measurement")) if state else None

    @callback
    def refresh(self):
        """Refresh room measurements, then hub policy, then notify entities."""
        for key, room in self.rooms.items():
            self.results[key] = self._calculate_room(key, room)
        self._refresh_hub()
        for listener in tuple(self.listeners):
            listener()

    def _calculate_room(self, key, room):
        climate = self.hass.states.get(room["climate"])
        attrs = (
            climate.attributes
            if climate and climate.state not in ("unknown", "unavailable")
            else {}
        )
        unit = self.hass.config.units.temperature_unit
        target = temperature(self.saved_targets.get(room["climate"], attrs).get("temperature"), unit)
        fallback = temperature(attrs.get("current_temperature"), unit)
        raw = {
            role: self.read_sensor(room[role]) for role in ROLES if room.get(role)
        }
        result = calculate(raw, target, self.params[key], fallback)
        result.update({role + "_temperature": value for role, value in raw.items()})
        result.update({
            name + "_temperature": self.read_sensor(room.get(name))
            for name in ("convector_water", "floor_mean_water")
        })
        return result

    def _room_demands_by_entity_id(self):
        """Keep diagnostic keys aligned with registry-renamed entities."""
        registry = er.async_get(self.hass)
        demands = {}
        for key, room in self.rooms.items():
            unique_id = uid(room, "heating_demand")
            entity_id = (
                registry.async_get_entity_id("sensor", DOMAIN, unique_id)
                or "sensor." + unique_id
            )
            demands[entity_id] = self.results[key]["heating_demand"]
        return demands

    def _refresh_hub(self):
        self.model_values, self.room_demands = calculate_models(
            self._room_demands_by_entity_id(), self.hub
        )
        self.global_value = self.model_values.get(self.hub["model"])
        thermostat_id = self.hub["thermostat"]
        thermostat = self.hass.states.get(thermostat_id) if thermostat_id else None
        (
            self.control_offset,
            self.control_reference,
            self.control_target,
            self.control_status,
        ) = recommendation(
            self.global_value, self.hub, thermostat, self.hass.config.units.temperature_unit
        )
        if validate(self.hub) or (
            thermostat_id
            and any(room["climate"] == thermostat_id for room in self.rooms.values())
        ):
            self.control_status = "invalid_configuration"
        if self.control_status == "in_sync":
            self.control_error = None

    async def async_set_parameter(self, room_key, key, value):
        lo, hi, _, _ = PARAMETERS[key]
        value = numeric(value)
        if value is None or not lo <= value <= hi:
            raise HomeAssistantError(f"CMS parameter must be between {lo} and {hi}")
        async with self.lock:
            new = deepcopy(self.params)
            new[room_key][key] = round(value, 1)
            await self.store.async_save(new)
            self.params = new
            self.refresh()
