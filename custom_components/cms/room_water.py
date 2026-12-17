"""Opt-in protection for individual heating thermostats."""
import asyncio

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store

from .circulation import ScheduledController
from .model import numeric

WATER_KEYS = ("convector_water", "floor_mean_water")
DEFAULT_MINIMUM = 27.0


def water_sources(room):
    return list(dict.fromkeys(room[key] for key in WATER_KEYS if room.get(key)))


def water_controls(room):
    sources = water_sources(room)
    if sources:
        yield "switch", "water_protection"
        yield "number", "water_minimum"
        if len(sources) > 1:
            yield "select", "water_source"


class RoomWaterController(ScheduledController):
    def __init__(self, runtime):
        super().__init__(runtime)
        self.store = Store(self.hass, 1, f"cms.{runtime.entry.entry_id}.room_water")
        self.saved = {}
        self.storage_error = False
        self._refresh_rooms()

    def _refresh_rooms(self):
        self.rooms = {r["climate"]: r for r in self.runtime.rooms.values()
                      if r.get("water_protection") and r.get("water_source") in water_sources(r)}

    def configure(self, room, key, value):
        """Keep device controls and the options flow on the same saved settings."""
        entry = self.runtime.entry
        sources = water_sources(room)
        if self.storage_error or not sources or room not in entry.options["rooms"]:
            raise HomeAssistantError("Reload CMS and check the room water sensors.")
        updated = {**room, key: value}
        updated.setdefault("water_source", sources[0])
        if updated["water_source"] not in sources:
            raise HomeAssistantError("Select a configured room water sensor.")
        if updated.get("water_protection") and any(
            other["key"] != room["key"] and other["climate"] == room["climate"]
            for other in entry.options["rooms"]
        ):
            raise HomeAssistantError("Cold water protection requires a dedicated room thermostat.")
        rooms = [updated if r["key"] == room["key"] else r for r in entry.options["rooms"]]
        self.hass.config_entries.async_update_entry(entry, options={**entry.options, "rooms": rooms})
        room.update(updated)
        self._refresh_rooms()
        self.runtime.refresh()
        self._schedule()

    async def async_load(self):
        try:
            self.saved = await self.store.async_load() or {}
        except Exception as err:
            self.storage_error = True
            self.rooms.clear()
            self.runtime.activity.publish(f"Room protection disabled, storage unavailable: {err}")
            return
        self.runtime.saved_targets = self.saved
        self.runtime.refresh()

    def _source_entities(self):
        # Device controls can enable protection or switch sources without a reload.
        sources = set(self.saved)
        for room in self.runtime.rooms.values():
            if sensors := water_sources(room):
                sources.update(sensors)
                sources.add(room["climate"])
        return sources

    async def _save(self, records):
        await self.store.async_save(records)
        self.saved = records
        self.runtime.saved_targets = records
        self.runtime.refresh()

    async def async_reconcile(self):
        for entity in set(self.rooms) | set(self.saved):
            try:
                await self._check(entity, self.rooms.get(entity))
            except Exception as err:
                self.runtime.activity.publish(f"{entity} water protection failed: {err}",
                                              key="water:" + entity, value=str(err))

    async def _check(self, entity, room):
        climate = self.hass.states.get(entity)
        if entity == self.runtime.hub.get("thermostat"):
            return
        if not climate or climate.state in ("unknown", "unavailable"):
            return
        saved = self.saved.get(entity)
        if climate.state not in ("heat", "off"):
            if saved:
                await self._release(entity)
            return
        water = self.runtime.read_sensor(room["water_source"]) if room else None
        if room and water is None:
            return
        minimum = room.get("water_minimum", DEFAULT_MINIMUM) if room else None
        if room and water <= minimum and climate.state == "heat":
            if not saved:
                await self._save({**self.saved, entity: {
                    "temperature": numeric(climate.attributes.get("temperature"))}})
            current = self.hass.states.get(entity)
            reading = self.runtime.read_sensor(room["water_source"])
            if not current or current.state != "heat" or reading is None or reading > minimum:
                if not saved:
                    await self._release(entity)
                return
            await self._call(entity, "set_hvac_mode", hvac_mode="off")
            self.runtime.activity.publish(f"{entity} paused at {water}°C", key=entity, value="paused")
        elif saved and (not room or water >= minimum + 1):
            if climate.state == "off":
                await self._call(entity, "set_hvac_mode", hvac_mode="heat")
            current = self.hass.states.get(entity)
            if not current or current.state != "heat":
                return
            target = saved["temperature"]
            if target is not None and numeric(current.attributes.get("temperature")) != target:
                await self._call(entity, "set_temperature", temperature=target)
            await self._release(entity)
            self.runtime.activity.publish(f"{entity} heating restored", key=entity, value="heat")
        elif saved and climate.state == "heat":
            await self._release(entity)

    async def _release(self, entity):
        await self._save({k: v for k, v in self.saved.items() if k != entity})

    async def _call(self, entity, service, **data):
        async with asyncio.timeout(15):
            await self.hass.services.async_call(
                "climate", service, {"entity_id": entity, **data}, blocking=True)
