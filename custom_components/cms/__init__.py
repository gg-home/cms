"""CMS config-entry lifecycle."""
from homeassistant.helpers import entity_registry as er, device_registry as dr
from homeassistant.helpers.storage import Store
from .const import DOMAIN, PLATFORMS, HUB_KEYS, hub_uid, uid, ACTIVITY_ID, circulation_entity_specs
from .model import sensor_keys, parameter_keys
from .runtime import Runtime
from .circulation import CirculationController
from .circulation_policy import settings_from as circulation_settings
from .room_water import RoomWaterController, water_controls
from .translation_cache import async_refresh_translations

async def async_setup_entry(hass, entry):
    await async_refresh_translations(hass)
    if "circulation" in entry.options:
        cleaned = circulation_settings(entry.options)
        if cleaned != entry.options["circulation"]:
            hass.config_entries.async_update_entry(
                entry, options={**entry.options, "circulation": cleaned})
    runtime = Runtime(hass, entry)
    await runtime.async_start()
    runtime.circulation = CirculationController(runtime)
    await runtime.circulation.async_load()
    runtime.room_water = RoomWaterController(runtime)
    await runtime.room_water.async_load()
    entry.runtime_data = runtime
    entry.async_on_unload(runtime.stop)
    # Remove only obsolete entities owned by this entry; never touch entities owned by another integration.
    expected = {hub_uid(key) for key in HUB_KEYS} | {ACTIVITY_ID}
    expected.update(unique_id for _, unique_id in circulation_entity_specs(runtime.circulation.settings))
    for room in runtime.rooms.values():
        expected.update(uid(room, key) for _, key in water_controls(room))
        expected.update(uid(room, key) for key in sensor_keys(room) + parameter_keys(room))
    registry = er.async_get(hass)
    for item in er.async_entries_for_config_entry(registry, entry.entry_id):
        if item.platform == DOMAIN and item.unique_id not in expected:
            registry.async_remove(item.entity_id)
    devices = dr.async_get(hass)
    for device in dr.async_entries_for_config_entry(devices, entry.entry_id):
        if any(domain == DOMAIN and (
            (ident.startswith("room:") and ident[5:] not in runtime.rooms)
            or (ident.startswith("circuit:") and ident[8:] not in getattr(runtime.circulation, "circuits", {}))
        ) for domain, ident in device.identifiers):
            devices.async_update_device(device.id, remove_config_entry_id=entry.entry_id)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    runtime.start_control()
    runtime.circulation.start()
    runtime.room_water.start()
    return True

async def async_unload_entry(hass, entry):
    await entry.runtime_data.room_water.async_stop()
    await entry.runtime_data.circulation.async_stop()
    await entry.runtime_data.async_stop_control()
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        entry.runtime_data.start_control()
        entry.runtime_data.circulation.start()
        entry.runtime_data.room_water.start()
        return False
    # Wait for any in-flight parameter save before a subsequent reload.
    async with entry.runtime_data.lock:
        entry.runtime_data.stop()
    return True

async def async_remove_entry(hass, entry):
    await Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.parameters").async_remove()
    await Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.circulation").async_remove()
    await Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.room_water").async_remove()
