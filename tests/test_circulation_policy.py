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
    def test_opt_in_and_validation(self):
        s = policy.settings_from({})
        self.assertFalse(s["enabled"])
        self.assertIsNone(policy.validate(s))
        self.assertIsNotNone(policy.validate(s | {"enabled": True}))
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
