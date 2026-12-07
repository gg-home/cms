"""Checks for the offline circulation threshold visualization."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools/circulation-temperature-calculator.html"


class CirculationCalculatorTests(unittest.TestCase):
    def test_exact_configuration_labels(self):
        html = TOOL.read_text(encoding="utf-8")
        strings = json.loads((ROOT / "custom_components/cms/translations/en.json").read_text(encoding="utf-8"))
        groups = strings["options"]["step"]["circulation_circuit"]["sections"]
        for group, key, field in (
            ("local_cold", "cold_stop", "cold"),
            ("local_low_demand", "residual_stop", "low"),
            ("local_recovery", "restart_feed", "restart"),
        ):
            self.assertIn(f'<label for="{field}">{groups[group]["data"][key]}', html)
        self.assertIn("tools/circulation-temperature-calculator.html",
                      (ROOT / "README.md").read_text(encoding="utf-8"))

    @unittest.skipUnless(shutil.which("node"), "Node.js is required")
    def test_threshold_geometry_and_script_syntax(self):
        html = TOOL.read_text(encoding="utf-8")
        scripts = re.findall(r"<script(?: [^>]*)?>([\\s\\S]*?)</script>", html)
        self.assertEqual(len(scripts), 2)
        subprocess.run(["node", "--check"], input="\n".join(scripts),
                       text=True, capture_output=True, check=True)
        result = subprocess.run(
            ["node", "-e", scripts[0] + "\nconsole.log(JSON.stringify([thresholdRegion(26,false),thresholdRegion(30,false),thresholdRegion(31,true),thresholdRegion(20,false),thresholdRegion(40,true)]));"],
            text=True, capture_output=True, check=True,
        )
        self.assertEqual(json.loads(result.stdout), [
            {"marker": 30, "left": 0, "width": 30},
            {"marker": 50, "left": 0, "width": 50},
            {"marker": 55, "left": 55, "width": 45},
            {"marker": 0, "left": 0, "width": 0},
            {"marker": 100, "left": 100, "width": 0},
        ])
