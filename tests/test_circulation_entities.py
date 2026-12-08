"""Verify the mode-specific entity inventory and retained diagnostics."""
import ast
import importlib
from pathlib import Path
import sys
import types
import unittest

ROOT = Path(__file__).resolve().parents[1] / "custom_components/cms"
package = types.ModuleType("cms_entity_inventory_test")
package.__path__ = [str(ROOT)]
sys.modules[package.__name__] = package
const = importlib.import_module(package.__name__ + ".const")
diagnostics = importlib.import_module(package.__name__ + ".circulation_diagnostics")


class CirculationEntitiesTests(unittest.TestCase):
    def test_shared_mode_retains_necessary_entities(self):
        self.assertEqual(set(const.circulation_entity_specs({})), {
            ("binary_sensor", "cms_circulation_allowed"),
            ("binary_sensor", "cms_circulation_block_cold_water"),
            ("binary_sensor", "cms_circulation_block_defrost"),
            ("binary_sensor", "cms_circulation_block_dhw"),
        })

    def test_independent_mode_removes_aggregates_and_retired_rule(self):
        settings = {"circuits": {}, "pumps": ["switch.l0_heatedfloor_pump", "switch.l1_heatedfloor_pump"]}
        self.assertEqual(set(const.circulation_entity_specs(settings)), {
            ("binary_sensor", "cms_circulation_block_defrost"),
            ("binary_sensor", "cms_circulation_block_dhw"),
            ("binary_sensor", "cms_circulation_l0_heatedfloor_pump_allowed"),
            ("binary_sensor", "cms_circulation_l1_heatedfloor_pump_allowed"),
            ("sensor", "cms_circulation_status"),
        })

    def test_independent_mode_with_no_pumps(self):
        self.assertEqual(len(const.circulation_entity_specs({"circuits": {}, "pumps": []})), 3)

    def test_diagnostics_preserved(self):
        controller = types.SimpleNamespace(
            blockers={"defrost": False, "dhw": None, "cold_water": True},
            settings={"enabled": True}, status="independent_suspensions",
            snapshot=["switch.a"], snapshot_pumps=["switch.a", "switch.b"],
            water=29, error=None, details={"switch.a": {"allowed": False}},
        )
        self.assertEqual(diagnostics.circulation_diagnostics(controller), {
            "active_blockers": ["cold_water"], "unknown_blockers": ["dhw"],
            "control_enabled": True, "status": "independent_suspensions",
            "saved_pumps": ["switch.a"], "snapshot_pumps": ["switch.a", "switch.b"],
            "water_temperature": 29, "last_error": None,
            "circuits": {"switch.a": {"allowed": False}},
        })

    def test_registry_cleanup_and_conflict_validation_use_shared_inventory(self):
        for path in ("__init__.py", "config_flow.py"):
            tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
            self.assertTrue(any(isinstance(node, ast.Call) and
                                isinstance(node.func, ast.Name) and
                                node.func.id == "circulation_entity_specs"
                                for node in ast.walk(tree)), path)
