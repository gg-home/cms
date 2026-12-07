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
        scripts = re.findall(r"<script(?: [^>]*)?>([\s\S]*?)</script>", html)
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

    @unittest.skipUnless(shutil.which("node"), "Node.js is required")
    def test_stateful_hysteresis_and_independent_recovery(self):
        html = TOOL.read_text(encoding="utf-8")
        script = re.search(r'<script id="calculator-model">([\s\S]*?)</script>', html).group(1)
        cases = """
let blocked=false;
const sequence=[31.5,27,26,27,28.5,29,27].map(w=>blocked=hysteresis(blocked,w,26,29));
const c={coldEnabled:true,lowEnabled:false,cold:26,low:30,restart:31,margin:1,local:26,feed:30,reduced:false,defrost:false,dhw:false};
const phases=[];
let phase="running";
function step(overrides={},complete=false){
  Object.assign(c,overrides);
  phase=independentDecision(phase,c,complete).phase;
  phases.push(phase);
}
step();step({local:28});step({feed:31});step({local:28});step({local:31},true);
step({dhw:true,feed:54});step();step({dhw:false,feed:30});step({feed:32});step({local:26},true);
const low={...c,lowEnabled:true,reduced:true,local:29,feed:31};
console.log(JSON.stringify({sequence,phases,lowAt:independentDecision("suspended",low).phase,lowAbove:independentDecision("suspended",{...low,feed:31.5}).phase}));
"""
        result = subprocess.run(["node", "-e", script + cases], text=True, capture_output=True, check=True)
        self.assertEqual(json.loads(result.stdout), {
            "sequence": [False, False, True, True, True, False, False],
            "phases": ["suspended", "suspended", "trial", "trial", "running",
                       "suspended", "suspended", "suspended", "trial", "suspended"],
            "lowAt": "suspended", "lowAbove": "trial",
        })

    @unittest.skipUnless(shutil.which("node"), "Node.js is required")
    def test_low_demand_simulator_matches_policy(self):
        import importlib
        import itertools
        import sys
        import types
        package = types.ModuleType("cms_calculator_policy")
        package.__path__ = [str(ROOT / "custom_components/cms")]
        sys.modules[package.__name__] = package
        policy = importlib.import_module(package.__name__ + ".circulation_policy")
        html = TOOL.read_text(encoding="utf-8")
        script = re.search(r'<script id="calculator-model">([\s\S]*?)</script>', html).group(1)
        cases = [dict(enabled=enabled, heatControl=control, acknowledged=ack,
                      demand=demand, cutoff=cutoff, water=water, stop=30)
                 for enabled, control, ack, demand, cutoff, water in itertools.product(
                     (True, False), (True, False), (True, False),
                     (0, 3, 5, 6, 20, 100), (0, 5, 10), (28, 29.5, 30, 30.5, 32))]
        result = subprocess.run(
            ["node", "-e", script + '\nconsole.log(JSON.stringify(JSON.parse(require("fs").readFileSync(0,"utf8")).map(lowDemandDecision)));'],
            input=json.dumps(cases), text=True, capture_output=True, check=True,
        )
        expected = [policy.low_demand_blocker(
            c["enabled"], c["heatControl"], -1 if c["demand"] <= c["cutoff"] else 0,
            "in_sync" if c["acknowledged"] else "pending", c["water"], c["stop"])
            for c in cases]
        self.assertEqual(json.loads(result.stdout), expected)
        self.assertIn('id="lowDemandMode"', html)
        self.assertIn('id="lowDemandPanel"', html)
