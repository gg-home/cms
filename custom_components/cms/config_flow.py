"""UI-only setup and room management."""
import re
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers import area_registry as ar, entity_registry as er
from homeassistant.helpers import selector as sel
from homeassistant.util import slugify

from .const import DOMAIN, HUB_KEYS, hub_uid, uid, ACTIVITY_ID, circulation_entity_specs
from .model import sensor_keys, parameter_keys
from .control import MAX_SYNC_INTERVAL_MINUTES, MIN_SYNC_INTERVAL_MINUTES, settings_from, validate
from .demand_models import MODELS
from .circulation_policy import STATE_SOURCE_DOMAINS, settings_from as circulation_settings, validate as validate_circulation
from .room_water import DEFAULT_MINIMUM, water_sources, water_controls

KEY_PATTERN = re.compile(r"^[a-z0-9]+(?:_[a-z0-9]+)*$")
SOURCE_KEYS = ("air", "floor", "convector_water", "floor_mean_water")
CIRCULATION_SECTIONS = {
    "defrost_protection": ("defrost_sensor", "defrost_active", "defrost_inactive"),
    "dhw_protection": ("dhw_sensor", "dhw_active", "dhw_inactive"),
}


def _flatten_circulation_form(user_input):
    """Translate presentation-only sections into the existing flat options."""
    result = {key: value for key, value in user_input.items() if key not in CIRCULATION_SECTIONS}
    for section_key, fields in CIRCULATION_SECTIONS.items():
        values = user_input.get(section_key, {})
        result.update({key: values[key] for key in fields if key in values})
    return result


def conflicts(hass, rooms, entry_id=None, circulation=None):
    expected = [("sensor", hub_uid(key)) for key in HUB_KEYS] + [("sensor", ACTIVITY_ID)]
    expected.extend(circulation_entity_specs(circulation or {}))
    for room in rooms:
        expected.extend((domain, uid(room, key)) for domain, key in water_controls(room))
        expected.extend(("sensor", uid(room, key)) for key in sensor_keys(room))
        expected.extend(("number", uid(room, key)) for key in parameter_keys(room))
    return _entity_conflict(hass, expected, entry_id)


def _entity_conflict(hass, expected, entry_id):
    registry = er.async_get(hass)
    for domain, unique_id in expected:
        entity_id = f"{domain}.{unique_id}"
        item = registry.async_get(entity_id)
        if item and not (item.platform == DOMAIN and item.config_entry_id == entry_id and item.unique_id == unique_id):
            return entity_id
        if item is None and hass.states.get(entity_id) is not None:
            return entity_id
    return None


def source_error(hass, entity_id):
    if not entity_id.startswith("sensor."):
        return "invalid_sensor"
    registry = er.async_get(hass)
    item = registry.async_get(entity_id)
    if entity_id.startswith("sensor.cms_") or (item and item.platform == DOMAIN):
        return "recursive_sensor"
    state = hass.states.get(entity_id)
    if state is None and item is None:
        return "invalid_sensor"
    if state and state.state not in ("unknown", "unavailable") and state.attributes.get("unit_of_measurement") not in ("°C", "°F", "K"):
        return "invalid_sensor"
    return None


def _climate_exists(hass, entity_id):
    """Accept registered climates even when their state is not yet available."""
    return entity_id.startswith("climate.") and (
        hass.states.get(entity_id) or er.async_get(hass).async_get(entity_id)
    )


def _percent_selector():
    return sel.NumberSelector(sel.NumberSelectorConfig(
        min=0, max=100, step=0.1, unit_of_measurement="%",
        mode=sel.NumberSelectorMode.BOX,
    ))


class CMSConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None):
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        conflict = conflicts(self.hass, [])
        if conflict:
            return self.async_abort(reason="entity_conflict", description_placeholders={"entity_id": conflict})
        if user_input is not None:
            return self.async_create_entry(title="gg-cms", data={})
        return self.async_show_form(step_id="user", data_schema=vol.Schema({}))

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return CMSOptionsFlow()


class CMSOptionsFlow(config_entries.OptionsFlowWithReload):
    @property
    def rooms(self):
        return [dict(room) for room in self.config_entry.options.get("rooms", [])]

    async def async_step_init(self, user_input=None):
        # Explicit labels prevent blank menu items if frontend translations are stale.
        # Home Assistant accepts a mapping of step IDs to display labels.
        options = {
            "demand_model": "Heating demand model",
            "heat_pump_control": "Heat pump control",
            "circulation_control": "Circulation control — global settings",
            "add_room": "Add room",
        }
        if self.rooms:
            options.update({"edit_room": "Edit room", "remove_room": "Remove room"})
        return self.async_show_menu(step_id="init", menu_options=options)

    def _save_hub(self, hub):
        return self._save_options(hub=hub)

    def _save_options(self, **updates):
        """Preserve unrelated and legacy options on every configuration write."""
        return self.async_create_entry(
            title="", data={**self.config_entry.options, **updates}
        )

    async def async_step_demand_model(self, user_input=None):
        hub = settings_from(self.config_entry.options)
        errors = {}
        if user_input is not None:
            candidate = hub | user_input
            if error := validate(candidate):
                errors["base"] = error
            else:
                return self._save_hub(candidate)
        percent = _percent_selector()
        schema = vol.Schema({
            vol.Required("model"): sel.SelectSelector(sel.SelectSelectorConfig(options=[{"value": k, "label": v[0]} for k,v in MODELS.items()], mode=sel.SelectSelectorMode.DROPDOWN)),
            vol.Required("hybrid_max_weight"): percent,
        })
        return self.async_show_form(step_id="demand_model", data_schema=self.add_suggested_values_to_schema(schema, hub if user_input is None else user_input), errors=errors)

    async def async_step_heat_pump_control(self, user_input=None):
        hub = settings_from(self.config_entry.options)
        errors = {}
        if user_input is not None:
            candidate = hub | user_input | {"thermostat": user_input.get("thermostat") or None}
            thermostat = candidate["thermostat"]
            if thermostat and not _climate_exists(self.hass, thermostat):
                errors["thermostat"] = "invalid_climate"
            elif thermostat and any(r["climate"] == thermostat for r in self.rooms):
                errors["thermostat"] = "feedback_thermostat"
            elif error := validate(candidate):
                errors["base"] = error
            else:
                return self._save_hub(candidate)
        percent = _percent_selector()
        schema = vol.Schema({
            vol.Optional("thermostat"): sel.EntitySelector(sel.EntitySelectorConfig(domain="climate")),
            vol.Required("enabled"): sel.BooleanSelector(),
            vol.Required("sync_interval_minutes"): sel.NumberSelector(sel.NumberSelectorConfig(
                min=MIN_SYNC_INTERVAL_MINUTES, max=MAX_SYNC_INTERVAL_MINUTES, step=1,
                unit_of_measurement="min", mode=sel.NumberSelectorMode.BOX)),
            vol.Required("stop_at"): percent,
            vol.Required("boost_1_at"): percent,
            vol.Required("boost_2_at"): percent,
            vol.Required("use_third_step"): sel.BooleanSelector(),
            vol.Required("boost_3_at"): percent,
        })
        suggested = {k: v for k,v in (hub if user_input is None else user_input).items() if v is not None}
        return self.async_show_form(step_id="heat_pump_control", data_schema=self.add_suggested_values_to_schema(schema, suggested), errors=errors)

    async def async_step_circulation_control(self, user_input=None):
        current = circulation_settings(self.config_entry.options)
        errors = {}
        sources = ("defrost_sensor", "dhw_sensor", "mode_sensor")
        if user_input is not None:
            user_input = _flatten_circulation_form(user_input)
            candidate = current | user_input | {k: user_input.get(k) or None for k in sources}
            candidate["pumps"] = user_input.get("pumps", [])
            candidate = circulation_settings({"circulation": candidate})
            registry = er.async_get(self.hass)
            for key in sources + ("pumps",):
                entities = candidate[key] if key == "pumps" else [candidate[key]]
                for entity_id in filter(None, entities):
                    item = registry.async_get(entity_id)
                    if ((item and item.platform == DOMAIN) or entity_id.split(".", 1)[-1].startswith("cms_")
                            or (not item and self.hass.states.get(entity_id) is None)):
                        errors[key] = "invalid_circulation_source"
            if _entity_conflict(
                    self.hass, circulation_entity_specs(candidate), self.config_entry.entry_id):
                errors["pumps"] = "circuit_entity_conflict"
            if error := validate_circulation(candidate):
                errors["base"] = error
            controller = getattr(getattr(self.config_entry, "runtime_data", None), "circulation", None)
            if (controller and controller.snapshot is not None
                    and set(candidate["pumps"]) != set(current["pumps"])):
                errors["pumps"] = "circulation_snapshot_pending"
            if not errors:
                return self._save_options(circulation=candidate)
        schema = {
            vol.Required("enabled"): sel.BooleanSelector(),
            vol.Optional("pumps"): sel.EntitySelector(sel.EntitySelectorConfig(domain="switch", multiple=True)),
        }
        for key in ("defrost", "dhw"):
            schema[vol.Optional(key + "_sensor")] = sel.EntitySelector(
                sel.EntitySelectorConfig(domain=list(STATE_SOURCE_DOMAINS[key])))
            for suffix in ("active", "inactive"):
                schema[vol.Required(key + "_" + suffix)] = sel.TextSelector()
        schema[vol.Optional("mode_sensor")] = sel.EntitySelector(sel.EntitySelectorConfig(domain="sensor"))
        # Sections are a presentation concern only: never store nested settings.
        values = current if user_input is None else candidate
        suggested = {k: v for k, v in values.items() if v is not None}
        by_field = {field.schema: (field, validator) for field, validator in schema.items()}
        form = dict(by_field[key] for key in ("enabled", "pumps", "mode_sensor"))
        form = dict(self.add_suggested_values_to_schema(vol.Schema(form), suggested).schema)
        collapsed = {
            "defrost_protection": not values["defrost_sensor"],
            "dhw_protection": not values["dhw_sensor"],
        }
        for group, fields in CIRCULATION_SECTIONS.items():
            group_schema = vol.Schema(dict(by_field[key] for key in fields))
            group_errors = [errors.pop(key) for key in fields if key in errors]
            if group_errors:
                errors[group] = group_errors[0]
            form[vol.Required(group)] = section(
                self.add_suggested_values_to_schema(group_schema, suggested),
                {"collapsed": collapsed[group] and not errors and not group_errors},
            )
        return self.async_show_form(step_id="circulation_control",
            data_schema=vol.Schema(form), errors=errors)

    async def async_step_add_room(self, user_input=None):
        errors = {}
        if user_input is not None:
            area_id = user_input["area_id"]
            area = ar.async_get(self.hass).async_get_area(area_id)
            if area is None:
                errors["area_id"] = "invalid_area"
            elif any(r["area_id"] == area_id for r in self.rooms):
                errors["area_id"] = "area_used"
            else:
                self._editing = None
                name = area.name
                key = slugify(name)
                if area.floor_id:
                    floor = slugify(area.floor_id)
                    if floor and not key.startswith(floor + "_"):
                        key = floor + "_" + key
                self._room = {"area_id": area_id, "name": name, "key": key}
                return await self.async_step_room_details()
        return self.async_show_form(step_id="add_room", data_schema=vol.Schema({vol.Required("area_id"): sel.AreaSelector()}), errors=errors)

    def _room_selector(self):
        return sel.SelectSelector(sel.SelectSelectorConfig(options=[{"value": r["key"], "label": r["name"] + " (" + r["key"] + ")"} for r in self.rooms], mode=sel.SelectSelectorMode.DROPDOWN))

    async def async_step_edit_room(self, user_input=None):
        if user_input is not None:
            room = next((r for r in self.rooms if r["key"] == user_input["room"]), None)
            if room:
                self._editing = room["key"]
                self._room = room
                return await self.async_step_room_details()
        return self.async_show_form(step_id="edit_room", data_schema=vol.Schema({vol.Required("room"): self._room_selector()}))

    async def async_step_room_details(self, user_input=None):
        room = self._room
        errors = {}
        placeholders = {"area": room["name"], "conflict": ""}
        if user_input is not None:
            key = self._editing or user_input.get("key", "")
            name = user_input["name"].strip()
            new = {"key": key, "area_id": room["area_id"], "name": name, "climate": user_input["climate"], "initial": room.get("initial", {})}
            new.update({k: user_input[k] for k in SOURCE_KEYS if user_input.get(k)})
            others = [r for r in self.rooms if r["key"] != self._editing]
            if not KEY_PATTERN.fullmatch(key) or len(key) > 60 or key.startswith("cms_"):
                errors["key"] = "invalid_key"
            elif any(r["key"] == key for r in others):
                errors["key"] = "key_used"
            if not name:
                errors["name"] = "invalid_name"
            climate = new["climate"]
            if not _climate_exists(self.hass, climate):
                errors["climate"] = "invalid_climate"
            if climate == settings_from(self.config_entry.options)["thermostat"]:
                errors["climate"] = "feedback_thermostat"
            if any(r["climate"] == climate and r.get("water_protection") for r in others):
                errors["climate"] = "shared_thermostat"
            for field in SOURCE_KEYS:
                if new.get(field) and (error := source_error(self.hass, new[field])):
                    errors[field] = error
            if new.get("air") and new.get("air") == new.get("floor"):
                errors["floor"] = "duplicate_sensor"
            if not errors:
                candidate = [new if r["key"] == self._editing else r for r in self.rooms] if self._editing else others + [new]
                if conflict := conflicts(self.hass, candidate, self.config_entry.entry_id,
                                         circulation_settings(self.config_entry.options)):
                    errors["base"] = "entity_conflict"
                    placeholders["conflict"] = conflict
                else:
                    if water_sources(new):
                        self._pending_room = new
                        self._pending_rooms = candidate
                        return await self.async_step_room_water()
                    return self._save_options(rooms=candidate)
        schema = {vol.Required("name"): sel.TextSelector()}
        if not self._editing:
            schema[vol.Required("key")] = sel.TextSelector()
        schema[vol.Required("climate")] = sel.EntitySelector(sel.EntitySelectorConfig(domain="climate"))
        # Deliberately global: wired sensors may be registered in a different area.
        # Include classless ESPHome/template sensors if they report a temperature unit.
        registry = er.async_get(self.hass)
        candidates = {state.entity_id for state in self.hass.states.async_all("sensor")
                      if (state.attributes.get("unit_of_measurement") in ("°C", "°F", "K")
                          or state.attributes.get("device_class") == "temperature")
                      and not source_error(self.hass, state.entity_id)}
        candidates.update(item.entity_id for item in registry.entities.values()
                          if (item.device_class or item.original_device_class) == "temperature"
                          and not source_error(self.hass, item.entity_id))
        candidates.update(room[k] for k in SOURCE_KEYS if room.get(k))
        selector_config = {"domain": "sensor"}
        if candidates:
            selector_config["include_entities"] = sorted(candidates)
        for key in SOURCE_KEYS:
            schema[vol.Optional(key)] = sel.EntitySelector(sel.EntitySelectorConfig(**selector_config))
        return self.async_show_form(step_id="room_details", data_schema=self.add_suggested_values_to_schema(vol.Schema(schema), user_input if user_input is not None else room), errors=errors, description_placeholders=placeholders)

    async def async_step_room_water(self, user_input=None):
        room = self._pending_room
        sources = water_sources(room)
        previous = self._room.get("water_source")
        errors = {}
        if user_input is not None:
            if user_input["water_source"] not in sources:
                errors["water_source"] = "invalid_sensor"
            elif user_input["water_protection"] and any(
                other["key"] != room["key"] and other["climate"] == room["climate"]
                for other in self._pending_rooms
            ):
                errors["base"] = "shared_thermostat"
            else:
                room.update(user_input)
                return self._save_options(rooms=self._pending_rooms)
        schema = vol.Schema({
            vol.Required("water_protection", default=bool(
                self._room.get("water_protection") and previous in sources)): sel.BooleanSelector(),
            vol.Required("water_source", default=previous if previous in sources else sources[0]):
                sel.SelectSelector(sel.SelectSelectorConfig(options=sources)),
            vol.Required("water_minimum", default=self._room.get("water_minimum", DEFAULT_MINIMUM)):
                sel.NumberSelector(sel.NumberSelectorConfig(min=0, max=60, step=0.5,
                                                            unit_of_measurement="°C", mode="box")),
        })
        return self.async_show_form(step_id="room_water", data_schema=schema, errors=errors,
                                    description_placeholders={"room": room["name"]})

    async def async_step_remove_room(self, user_input=None):
        if user_input is not None and user_input.get("confirm"):
            return self._save_options(
                rooms=[r for r in self.rooms if r["key"] != user_input["room"]]
            )
        return self.async_show_form(step_id="remove_room", data_schema=vol.Schema({vol.Required("room"): self._room_selector(), vol.Required("confirm", default=False): sel.BooleanSelector()}), errors={"confirm": "confirm_remove"} if user_input is not None else {})
