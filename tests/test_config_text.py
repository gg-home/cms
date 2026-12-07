"""Regression checks for the configuration menu and English UI text."""
import ast
import json
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1] / "custom_components" / "cms"


class ConfigTextTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.strings = json.loads((ROOT / "strings.json").read_text(encoding="utf-8"))
        self.steps = self.strings["options"]["step"]

    async def test_menu_uses_explicit_labels_and_preserves_step_ids(self):
        # Exercise the menu method in isolation, without requiring HA Core.
        tree = ast.parse((ROOT / "config_flow.py").read_text(encoding="utf-8"))
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef)
                   and n.name == "CMSOptionsFlow")
        method = next(n for n in cls.body if isinstance(n, ast.AsyncFunctionDef)
                      and n.name == "async_step_init")
        namespace = {}
        exec(compile(ast.Module(body=[method], type_ignores=[]), "<menu>", "exec"), namespace)
        for rooms in ([], [{"key": "room"}]):
            flow = SimpleNamespace(rooms=rooms, async_show_menu=lambda **kw: kw)
            result = await namespace["async_step_init"](flow)
            expected = ["demand_model", "heat_pump_control", "circulation_control", "circulation_circuits", "add_room"]
            if rooms:
                expected.extend(["edit_room", "remove_room"])
            self.assertEqual(result["step_id"], "init")
            self.assertEqual(list(result["menu_options"]), expected)
            self.assertEqual(result["menu_options"],
                             {k: self.steps["init"]["menu_options"][k] for k in expected})
            self.assertTrue(all(result["menu_options"].values()))

    def test_english_translation_matches_source(self):
        english = json.loads((ROOT / "translations" / "en.json").read_text(encoding="utf-8"))
        self.assertEqual(english, self.strings)

    def test_all_hub_fields_have_labels_and_help(self):
        for name, fields in {
            "demand_model": {"model", "hybrid_max_weight"},
            "heat_pump_control": {"thermostat", "enabled", "stop_at", "boost_1_at",
                                  "boost_2_at", "use_third_step", "boost_3_at",
                                  "sync_interval_minutes"},
            "circulation_control": {"enabled", "pumps", "defrost_sensor", "defrost_active",
                                    "defrost_inactive", "dhw_sensor", "dhw_active", "dhw_inactive",
                                    "water_sensor", "cold_enabled", "cold_stop", "cold_resume",
                                    "low_demand_enabled", "residual_stop", "recovery_seconds"},
        }.items():
            with self.subTest(step=name):
                step = self.steps[name]
                self.assertTrue(step["title"].strip())
                self.assertTrue(step["description"].strip())
                for key in fields:
                    fields_by_group = [step, *step.get("sections", {}).values()]
                    group = next(group for group in fields_by_group if key in group.get("data", {}))
                    self.assertTrue(group["data"][key].strip())
                    self.assertTrue(group["data_description"][key].strip())

    def test_options_writes_preserve_unrelated_settings(self):
        tree = ast.parse((ROOT / "config_flow.py").read_text(encoding="utf-8"))
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef)
                   and n.name == "CMSOptionsFlow")
        method = next(n for n in cls.body if isinstance(n, ast.FunctionDef)
                      and n.name == "_save_options")
        namespace = {}
        exec(compile(ast.Module(body=[method], type_ignores=[]), "<options>", "exec"), namespace)
        original = {"rooms": [{"key": "bed"}], "hub": {"model": "max"}, "legacy": 42}
        flow = SimpleNamespace(
            config_entry=SimpleNamespace(options=original),
            async_create_entry=lambda **kw: kw,
        )
        save = namespace["_save_options"]
        self.assertEqual(save(flow, hub={"model": "hybrid"})["data"],
                         {**original, "hub": {"model": "hybrid"}})
        self.assertEqual(save(flow, rooms=[])["data"], {**original, "rooms": []})
        self.assertEqual(original, {"rooms": [{"key": "bed"}], "hub": {"model": "max"}, "legacy": 42})

    def test_room_demand_explanation_and_sensor_help(self):
        step = self.steps["room_details"]
        for phrase in (
            "How room heating demand is calculated",
            "Temperature error = desired room temperature",
            "Heating demand = temperature error",
            "21.05°C", "0.75°C", "50% heating",
            "full demand error", "Configuration number entities",
            "weight of zero", "Water temperatures are diagnostic only",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, step["description"])
        for field in ("climate", "air", "floor", "convector_water", "floor_mean_water"):
            self.assertTrue(step["data_description"][field].strip())

    def test_dhw_selector_uses_shared_source_domains(self):
        tree = ast.parse((ROOT / "config_flow.py").read_text(encoding="utf-8"))
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef)
                   and n.name == "CMSOptionsFlow")
        method = next(n for n in cls.body if isinstance(n, ast.AsyncFunctionDef)
                      and n.name == "async_step_circulation_control")
        self.assertTrue(any(isinstance(n, ast.Name) and n.id == "STATE_SOURCE_DOMAINS"
                            for n in ast.walk(method)))

    def test_circulation_sections_preserve_flat_settings(self):
        tree = ast.parse((ROOT / "config_flow.py").read_text(encoding="utf-8"))
        assignment = next(n for n in tree.body if isinstance(n, ast.Assign)
                          and any(isinstance(t, ast.Name) and t.id == "CIRCULATION_SECTIONS"
                                  for t in n.targets))
        method = next(n for n in tree.body if isinstance(n, ast.FunctionDef)
                      and n.name == "_flatten_circulation_form")
        namespace = {}
        exec(compile(ast.Module(body=[assignment, method], type_ignores=[]),
                     "<circulation form>", "exec"), namespace)
        groups = namespace["CIRCULATION_SECTIONS"]
        sections = self.steps["circulation_control"]["sections"]
        self.assertEqual(list(groups), list(sections))
        for group, fields in groups.items():
            self.assertEqual(set(fields), set(sections[group]["data"]))
            self.assertTrue(sections[group]["name"])
            self.assertTrue(sections[group]["description"])
        original = {"enabled": True, "pumps": ["switch.pump"],
                    "defrost_sensor": "sensor.defrost", "defrost_active": "Defrost",
                    "defrost_inactive": "Normal", "dhw_sensor": "switch.dhw",
                    "dhw_active": "on", "dhw_inactive": "off",
                    "water_sensor": "sensor.water", "cold_enabled": False,
                    "cold_stop": 25, "cold_resume": 28, "low_demand_enabled": True,
                    "residual_stop": 31, "recovery_seconds": 45,
                    "recovery_sensor": "sensor.feed", "post_dhw_seconds": 120}
        nested = {key: original[key] for key in ("enabled", "pumps")}
        for group, fields in groups.items():
            nested[group] = {key: original[key] for key in fields}
        self.assertEqual(namespace["_flatten_circulation_form"](nested), original)
        self.assertEqual(namespace["_flatten_circulation_form"](original), original)
        del nested["dhw_protection"]["dhw_sensor"]
        self.assertNotIn("dhw_sensor", namespace["_flatten_circulation_form"](nested))

    def test_individual_circuit_form_has_grouped_fields_and_help(self):
        step = self.steps["circulation_circuit"]
        self.assertTrue(step["data_description"]["water_sensor"])
        for section_name, fields in {
            "local_cold": {"cold_enabled", "cold_stop"},
            "local_low_demand": {"low_demand_enabled", "residual_stop"},
            "local_recovery": {"restart_feed", "feed_margin", "recovery_seconds", "stabilization_seconds", "retry_seconds"},
        }.items():
            group = step["sections"][section_name]
            self.assertEqual(set(group["data"]), fields)
            self.assertEqual(set(group["data_description"]), fields)
            self.assertTrue(group["description"])

    def test_all_options_fields_have_english_labels_and_help(self):
        for step_id, step in self.steps.items():
            for section_id, group in [(None, step), *step.get("sections", {}).items()]:
                with self.subTest(step=step_id, section=section_id):
                    if section_id:
                        self.assertTrue(group["name"].strip())
                        self.assertNotEqual(group["name"], section_id)
                        self.assertTrue(group["description"].strip())
                    for key, label in group.get("data", {}).items():
                        self.assertTrue(label.strip())
                        self.assertNotEqual(label, key)
                        self.assertTrue(group["data_description"][key].strip())

    def test_circulation_translations_match_frontend_lookup_paths(self):
        # Mirror Home Assistant options-flow frontend lookup:
        # component.<domain>.options.step.<step>.sections.<section>.data.<field>
        def flatten(data, prefix=""):
            result = {}
            for key, value in data.items():
                path = f"{prefix}.{key}" if prefix else key
                if isinstance(value, dict):
                    result.update(flatten(value, path))
                elif isinstance(value, str):
                    result[path] = value
            return result
        english = json.loads((ROOT / "translations" / "en.json").read_text(encoding="utf-8"))
        resources = flatten(english, "component.cms")
        tree = ast.parse((ROOT / "config_flow.py").read_text(encoding="utf-8"))
        for step, constant, direct in (
            ("circulation_control", "CIRCULATION_SECTIONS", ("enabled", "pumps")),
            ("circulation_circuit", "CIRCUIT_SECTIONS", ("name", "water_sensor")),
        ):
            assignment = next(node for node in tree.body if isinstance(node, ast.Assign)
                              and any(isinstance(t, ast.Name) and t.id == constant
                                      for t in node.targets))
            sections = ast.literal_eval(assignment.value)
            prefix = f"component.cms.options.step.{step}"
            for key in direct:
                self.assertTrue(resources[f"{prefix}.data.{key}"])
                self.assertTrue(resources[f"{prefix}.data_description.{key}"])
            for section, fields in sections.items():
                section_prefix = f"{prefix}.sections.{section}"
                self.assertTrue(resources[f"{section_prefix}.name"])
                self.assertTrue(resources[f"{section_prefix}.description"])
                for key in fields:
                    self.assertTrue(resources[f"{section_prefix}.data.{key}"])
                    self.assertTrue(resources[f"{section_prefix}.data_description.{key}"])

    def test_circulation_documentation_uses_exact_ui_labels(self):
        readme = (ROOT.parents[1] / "README.md").read_text(encoding="utf-8")
        for step_id in ("circulation_control", "circulation_circuit"):
            step = self.steps[step_id]
            groups = [step, *[group for group in step.get("sections", {}).values()
                              if not group["name"].startswith("Legacy")]]
            for group in groups:
                for label in group.get("data", {}).values():
                    with self.subTest(step=step_id, label=label):
                        self.assertIn(f"| {label} |", readme)
        circuit = self.steps["circulation_circuit"]["sections"]
        self.assertEqual(circuit["local_cold"]["data"]["cold_stop"], "Cold water stop temperature")
        self.assertEqual(circuit["local_low_demand"]["data"]["residual_stop"], "Low demand stop temperature")
        self.assertEqual(circuit["local_recovery"]["data"]["restart_feed"], "Restart feed temperature")
