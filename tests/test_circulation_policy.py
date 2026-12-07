"""Pure circulation policy regressions."""
import importlib
from pathlib import Path
import sys
import types
import unittest

package = types.ModuleType("cms_circulation_test")
package.__path__ = [str(Path(__file__).resolve().parents[1] / "custom_components/cms")]
sys.modules[package.__name__] = package
policy = importlib.import_module(package.__name__ + ".circulation_policy")


class PolicyTests(unittest.TestCase):
    def test_overlap_and_unknown(self):
        self.assertFalse(policy.permission({"defrost": True, "dhw": True}))
        self.assertFalse(policy.permission({"defrost": False, "dhw": True}))
        self.assertIsNone(policy.permission({"defrost": False, "dhw": None}))
        self.assertFalse(policy.permission({"defrost": True, "dhw": None}))
        self.assertTrue(policy.permission({"defrost": False, "dhw": False}))

    def test_state_and_hysteresis(self):
        self.assertIsNone(policy.state_blocker("sensor.a", "unexpected", "on", "off"))
        self.assertFalse(policy.state_blocker(None, None, "on", "off"))
        for water, previous, expected in [(26, False, True), (27, True, True),
                                          (27, False, False), (27, None, True),
                                          (29, True, False), (None, True, None)]:
            self.assertIs(policy.cold_blocker(True, water, 26, 29, previous), expected)

    def test_opt_in_and_validation(self):
        s = policy.settings_from({})
        self.assertFalse(s["enabled"])
        self.assertIsNone(policy.validate(s))
        self.assertIsNotNone(policy.validate(s | {"enabled": True}))
        self.assertIsNotNone(policy.validate(s | {"cold_enabled": True}))
        self.assertIsNotNone(policy.validate(s | {"cold_resume": 25}))

    def test_dhw_switch_is_supported_and_cannot_be_a_managed_pump(self):
        settings = policy.settings_from({"circulation": {
            "enabled": True, "pumps": ["switch.floor_pump"],
            "dhw_sensor": "switch.force_dhw",
        }})
        self.assertIn("switch", policy.STATE_SOURCE_DOMAINS["dhw"])
        self.assertIsNone(policy.validate(settings))
        self.assertTrue(policy.state_blocker(settings["dhw_sensor"], "on", "on", "off"))
        self.assertFalse(policy.state_blocker(settings["dhw_sensor"], "off", "on", "off"))
        self.assertIsNone(policy.state_blocker(settings["dhw_sensor"], "unavailable", "on", "off"))
        self.assertEqual(policy.validate(settings | {"dhw_sensor": "switch.floor_pump"}),
                         "circulation_source_is_pump")
        self.assertEqual(policy.validate(settings | {"dhw_sensor": "light.dhw"}),
                         "invalid_circulation_source")

    def test_obsolete_low_demand_settings_are_normalized_without_mutating_input(self):
        original = {"circulation": {"cold_enabled": False, "cold_stop": 25,
                    "low_demand_enabled": True, "residual_stop": 30, "cold_resume": 29,
                    "circuits": {"switch.a": {"cold_enabled": True, "cold_stop": 24,
                                  "low_demand_enabled": True, "residual_stop": 31,
                                  "restart_feed": 29},
                                 "switch.b": {"cold_enabled": False, "cold_stop": 27,
                                  "low_demand_enabled": True, "residual_stop": 32,
                                  "restart_feed": 31},
                                 "switch.c": {"cold_enabled": False, "low_demand_enabled": False}}}}
        migrated = policy.settings_from(original)
        self.assertTrue(migrated["cold_enabled"])
        self.assertEqual(migrated["cold_stop"], 25)
        self.assertEqual(migrated["cold_resume"], 29)
        self.assertNotIn("residual_stop", migrated)
        for pump, stop, restart in (("switch.a", 24, 29), ("switch.b", 27, 31)):
            circuit = migrated["circuits"][pump]
            self.assertTrue(circuit["cold_enabled"])
            self.assertEqual(circuit["cold_stop"], stop)
            self.assertEqual(circuit["restart_feed"], restart)
            self.assertNotIn("low_demand_enabled", circuit)
            self.assertNotIn("residual_stop", circuit)
        self.assertFalse(migrated["circuits"]["switch.c"]["cold_enabled"])
        self.assertTrue(original["circulation"]["circuits"]["switch.b"]["low_demand_enabled"])
        self.assertEqual(policy.settings_from({"circulation": migrated}), migrated)

    def test_recovery_depends_only_on_temperature(self):
        circuit_policy = importlib.import_module(package.__name__ + ".circuit_policy")
        c = circuit_policy.CIRCUIT_DEFAULTS | {"cold_enabled": True, "cold_stop": 26, "restart_feed": 29}
        self.assertEqual(circuit_policy.recovery_blockers(c, True, 28, 25), {"recovery_feed": True})
        self.assertEqual(circuit_policy.recovery_blockers(c, True, 29, 25), {"recovery_feed": False})
        self.assertEqual(circuit_policy.recovery_blockers(c, True, 32, None), {"recovery_feed": None})
