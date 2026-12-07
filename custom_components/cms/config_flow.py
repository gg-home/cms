"""UI-only setup and room management."""
import re
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers import area_registry as ar, entity_registry as er
from homeassistant.helpers import selector as sel
from homeassistant.util import slugify

from .const import DOMAIN, HUB_KEYS, hub_uid, uid, CIRCULATION_KEYS, ACTIVITY_ID, circuit_uid
from .model import sensor_keys, parameter_keys
from .control import MAX_SYNC_INTERVAL_MINUTES, MIN_SYNC_INTERVAL_MINUTES, settings_from, validate
from .demand_models import MODELS
from .circulation_policy import STATE_SOURCE_DOMAINS, settings_from as circulation_settings, validate as validate_circulation
from .circuit_policy import circuit_settings, independent_settings

KEY_PATTERN = re.compile(r"^[a-z0-9]+(?:_[a-z0-9]+)*$")
SOURCE_KEYS = ("air", "floor", "convector_water", "floor_mean_water")
CIRCULATION_SECTIONS = {
    "defrost_protection": ("defrost_sensor", "defrost_active", "defrost_inactive"),
    "dhw_protection": ("dhw_sensor", "dhw_active", "dhw_inactive"),
    "water_source": ("water_sensor",),
    "cold_protection": ("cold_enabled", "cold_stop", "cold_resume"),
    "low_demand_protection": ("low_demand_enabled", "residual_stop"),
    "restart_policy": ("recovery_seconds",),
    "feed_recovery": ("recovery_sensor", "post_dhw_seconds"),
}


CIRCUIT_SECTIONS = {
    "local_cold": ("cold_enabled", "cold_stop"),
    "local_low_demand": ("low_demand_enabled", "residual_stop"),
    "local_recovery": ("restart_feed", "feed_margin", "recovery_seconds", "stabilization_seconds", "retry_seconds"),
}


def _flatten_sections(user_input, sections):
    """Flatten form sections without storing presentation keys."""
    result = {key: value for key, value in user_input.items() if key not in sections}
    for section_key, fields in sections.items():
        values = user_input.get(section_key, {})
        result.update({key: values[key] for key in fields if key in values})
    return result


def _flatten_circulation_form(user_input):
    """Translate presentation-only sections into the existing flat options."""
    result = {key: value for key, value in user_input.items() if key not in CIRCULATION_SECTIONS}
    for section_key, fields in CIRCULATION_SECTIONS.items():
        values = user_input.get(section_key, {})
        result.update({key: values[key] for key in fields if key in values})
    return result


def conflicts(hass, rooms, entry_id=None):
    registry = er.async_get(hass)
    expected = [("sensor", hub_uid(key)) for key in HUB_KEYS] + [("sensor", ACTIVITY_ID)]
    expected.extend(("binary_sensor", "cms_circulation_" + key) for key in CIRCULATION_KEYS)
    for room in rooms:
        expected.extend(("sensor", uid(room, key)) for key in sensor_keys(room))
        expected.extend(("number", uid(room, key)) for key in parameter_keys(room))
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
            return self.async_create_entry(title="CMS", data={})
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
            "circulation_circuits": "Configure individual circulation circuits",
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
        independent = "circuits" in current
        sources = ("defrost_sensor", "dhw_sensor", "recovery_sensor") + (() if independent else ("water_sensor",))
        if user_input is not None:
            user_input = _flatten_circulation_form(user_input)
            candidate = current | user_input | {k: user_input.get(k) or None for k in sources}
            candidate["pumps"] = user_input.get("pumps", [])
            if independent:
                candidate = independent_settings(candidate)
            registry = er.async_get(self.hass)
            for key in sources + ("pumps",):
                entities = candidate[key] if key == "pumps" else [candidate[key]]
                for entity_id in filter(None, entities):
                    item = registry.async_get(entity_id)
                    if ((item and item.platform == DOMAIN) or entity_id.split(".", 1)[-1].startswith("cms_")
                            or (not item and self.hass.states.get(entity_id) is None)):
                        errors[key] = "invalid_circulation_source"
            for field in ("water_sensor", "recovery_sensor"):
                if field in sources and candidate[field] and source_error(self.hass, candidate[field]):
                    errors[field] = "invalid_sensor"
            if independent:
                for pump in candidate["pumps"]:
                    unique_id = circuit_uid(pump)
                    item = registry.async_get("binary_sensor." + unique_id)
                    if ((item and not (item.platform == DOMAIN and item.config_entry_id == self.config_entry.entry_id
                                      and item.unique_id == unique_id))
                            or (item is None and self.hass.states.get("binary_sensor." + unique_id) is not None)):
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
        schema[vol.Optional("water_sensor")] = sel.EntitySelector(sel.EntitySelectorConfig(domain="sensor"))
        schema[vol.Optional("recovery_sensor")] = sel.EntitySelector(sel.EntitySelectorConfig(domain="sensor"))
        schema[vol.Required("post_dhw_seconds")] = sel.NumberSelector(sel.NumberSelectorConfig(
            min=0, max=900, step=1, unit_of_measurement="s", mode=sel.NumberSelectorMode.BOX))
        schema[vol.Required("cold_enabled")] = sel.BooleanSelector()
        schema[vol.Required("low_demand_enabled")] = sel.BooleanSelector()
        for key in ("cold_stop", "cold_resume", "residual_stop"):
            schema[vol.Required(key)] = sel.NumberSelector(sel.NumberSelectorConfig(
                min=0, max=90, step=0.1, unit_of_measurement="°C", mode=sel.NumberSelectorMode.BOX))
        schema[vol.Required("recovery_seconds")] = sel.NumberSelector(sel.NumberSelectorConfig(
            min=0, max=600, step=1, unit_of_measurement="s", mode=sel.NumberSelectorMode.BOX))
        # Sections are a presentation concern only: never store nested settings.
        values = current if user_input is None else candidate
        suggested = {k: v for k, v in values.items() if v is not None}
        by_field = {field.schema: (field, validator) for field, validator in schema.items()}
        form = dict(by_field[key] for key in ("enabled", "pumps"))
        form = dict(self.add_suggested_values_to_schema(vol.Schema(form), suggested).schema)
        collapsed = {
            "defrost_protection": not values["defrost_sensor"],
            "dhw_protection": not values["dhw_sensor"],
            "water_source": not (values["water_sensor"] or values["cold_enabled"] or values["low_demand_enabled"]),
            "cold_protection": not values["cold_enabled"],
            "low_demand_protection": not values["low_demand_enabled"],
            "restart_policy": False,
            "feed_recovery": False,
        }
        for group, fields in CIRCULATION_SECTIONS.items():
            if independent and group in ("water_source", "cold_protection", "low_demand_protection", "restart_policy"):
                continue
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

    async def async_step_circulation_circuits(self, user_input=None):
        current = circulation_settings(self.config_entry.options)
        if not current["pumps"]:
            return self.async_abort(reason="no_circulation_pumps")
        if user_input is not None and user_input["pump"] in current["pumps"]:
            self._circuit_pump = user_input["pump"]
            return await self.async_step_circulation_circuit()
        choices = []
        for pump in current["pumps"]:
            state = self.hass.states.get(pump)
            name = circuit_settings(current, pump)["name"]
            if "circuits" not in current and state:
                name = state.attributes.get("friendly_name", name)
            choices.append({"value": pump, "label": name + " (" + pump + ")"})
        return self.async_show_form(step_id="circulation_circuits", data_schema=vol.Schema({
            vol.Required("pump"): sel.SelectSelector(sel.SelectSelectorConfig(
                options=choices, mode=sel.SelectSelectorMode.DROPDOWN))
        }))

    async def async_step_circulation_circuit(self, user_input=None):
        current = circulation_settings(self.config_entry.options)
        pump = self._circuit_pump
        circuit = circuit_settings(current, pump)
        errors = {}
        if user_input is not None:
            user_input = _flatten_sections(user_input, CIRCUIT_SECTIONS)
            circuit = circuit | user_input | {"water_sensor": user_input.get("water_sensor") or None}
            candidate = independent_settings(current)
            candidate["circuits"][pump] = circuit
            if circuit["water_sensor"] and source_error(self.hass, circuit["water_sensor"]):
                errors["water_sensor"] = "invalid_sensor"
            if error := validate_circulation(candidate):
                errors["base"] = error
            registry = er.async_get(self.hass)
            for managed in candidate["pumps"]:
                unique_id = circuit_uid(managed)
                item = registry.async_get("binary_sensor." + unique_id)
                if ((item and not (item.platform == DOMAIN and item.config_entry_id == self.config_entry.entry_id
                                  and item.unique_id == unique_id))
                        or (item is None and self.hass.states.get("binary_sensor." + unique_id) is not None)):
                    errors["base"] = "circuit_entity_conflict"
            if not errors:
                return self._save_options(circulation=candidate)
        schema = {
            vol.Required("name"): sel.TextSelector(),
            vol.Optional("water_sensor"): sel.EntitySelector(sel.EntitySelectorConfig(domain="sensor")),
            vol.Required("cold_enabled"): sel.BooleanSelector(),
            vol.Required("cold_stop"): sel.NumberSelector(sel.NumberSelectorConfig(
                min=0, max=90, step=0.1, unit_of_measurement="°C", mode=sel.NumberSelectorMode.BOX)),
            vol.Required("low_demand_enabled"): sel.BooleanSelector(),
            vol.Required("residual_stop"): sel.NumberSelector(sel.NumberSelectorConfig(
                min=0, max=90, step=0.1, unit_of_measurement="°C", mode=sel.NumberSelectorMode.BOX)),
            vol.Required("restart_feed"): sel.NumberSelector(sel.NumberSelectorConfig(
                min=0, max=90, step=0.1, unit_of_measurement="°C", mode=sel.NumberSelectorMode.BOX)),
            vol.Required("feed_margin"): sel.NumberSelector(sel.NumberSelectorConfig(
                min=0, max=10, step=0.1, unit_of_measurement="°C", mode=sel.NumberSelectorMode.BOX)),
        }
        for key, lo, hi in (("recovery_seconds", 0, 600), ("stabilization_seconds", 15, 1800),
                            ("retry_seconds", 30, 3600)):
            schema[vol.Required(key)] = sel.NumberSelector(sel.NumberSelectorConfig(
                min=lo, max=hi, step=1, unit_of_measurement="s", mode=sel.NumberSelectorMode.BOX))
        suggested = {k: v for k, v in circuit.items() if v is not None}
        by_field = {field.schema: (field, validator) for field, validator in schema.items()}
        form = dict(self.add_suggested_values_to_schema(
            vol.Schema(dict(by_field[key] for key in ("name", "water_sensor"))), suggested).schema)
        collapsed = {"local_cold": not circuit["cold_enabled"],
                     "local_low_demand": not circuit["low_demand_enabled"], "local_recovery": False}
        for group, fields in CIRCUIT_SECTIONS.items():
            group_schema = vol.Schema(dict(by_field[key] for key in fields))
            group_errors = [errors.pop(key) for key in fields if key in errors]
            if group_errors:
                errors[group] = group_errors[0]
            form[vol.Required(group)] = section(
                self.add_suggested_values_to_schema(group_schema, suggested),
                {"collapsed": collapsed[group] and not errors})
        return self.async_show_form(step_id="circulation_circuit",
            description_placeholders={"pump": pump}, data_schema=vol.Schema(form), errors=errors)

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
            for field in SOURCE_KEYS:
                if new.get(field) and (error := source_error(self.hass, new[field])):
                    errors[field] = error
            if new.get("air") and new.get("air") == new.get("floor"):
                errors["floor"] = "duplicate_sensor"
            if not errors:
                candidate = [new if r["key"] == self._editing else r for r in self.rooms] if self._editing else others + [new]
                if conflict := conflicts(self.hass, candidate, self.config_entry.entry_id):
                    errors["base"] = "entity_conflict"
                    placeholders["conflict"] = conflict
                else:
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

    async def async_step_remove_room(self, user_input=None):
        if user_input is not None and user_input.get("confirm"):
            return self._save_options(
                rooms=[r for r in self.rooms if r["key"] != user_input["room"]]
            )
        return self.async_show_form(step_id="remove_room", data_schema=vol.Schema({vol.Required("room"): self._room_selector(), vol.Required("confirm", default=False): sel.BooleanSelector()}), errors={"confirm": "confirm_remove"} if user_input is not None else {})
