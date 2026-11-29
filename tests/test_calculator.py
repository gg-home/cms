"""Keep the standalone browser calculator in sync with the Python room model."""
import importlib.util
import itertools
import json
from pathlib import Path
import re
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("cms_calculator_reference", ROOT / "custom_components/cms/model.py")
model = importlib.util.module_from_spec(spec)
spec.loader.exec_module(model)
demand_spec = importlib.util.spec_from_file_location(
    "cms_calculator_demand_models", ROOT / "custom_components/cms/demand_models.py"
)
demand_models = importlib.util.module_from_spec(demand_spec)
demand_spec.loader.exec_module(demand_models)


@unittest.skipUnless(shutil.which("node"), "Node.js is required for calculator parity tests")
class CalculatorTests(unittest.TestCase):
    def test_browser_model_matches_python(self):
        html = (ROOT / "tools/room-demand-calculator.html").read_text(encoding="utf-8")
        script = re.search(r'<script id="calculator-model">([\s\S]*?)</script>', html).group(1)
        cases = []
        for air, floor, target, full in itertools.product(
            ({"configured": False, "value": 20, "weight": 1, "offset": 0},
             {"configured": True, "value": None, "weight": 1, "offset": 0},
             {"configured": True, "value": 20, "weight": 1, "offset": 0},
             {"configured": True, "value": 19.5, "weight": 0, "offset": 0},
             {"configured": True, "value": 19.5, "weight": 2.3, "offset": -0.4}),
            ({"configured": False, "value": 22, "weight": 1.1, "offset": 0},
             {"configured": True, "value": None, "weight": 1.1, "offset": 0},
             {"configured": True, "value": 22, "weight": 1.1, "offset": 0},
             {"configured": True, "value": 22.5, "weight": 0.7, "offset": 0.3}),
            (None, 19, 21.8, 25),
            (0.5, 1.5, 3),
        ):
            cases.append(dict(air=air, floor=floor, target=target, full=full, fallback=21))
        cases.append(dict(air=cases[0]["air"], floor=cases[0]["floor"],
                          target=21.8, full=1.5, fallback=None))
        # Exact half-even ties and binary floating point near ties.
        for value in (20.125, 20.375, 20.675, -0.125, -0.375):
            cases.append(dict(air=cases[0]["air"], floor=cases[0]["floor"],
                              target=21.8, full=1.5, fallback=value))
        result = subprocess.run(
            ["node", "-e", script + '\nconsole.log(JSON.stringify(JSON.parse(require("fs").readFileSync(0,"utf8")).map(calculateRoom)));'],
            input=json.dumps(cases), text=True, capture_output=True, check=True,
        )
        actual = json.loads(result.stdout)
        self.assertEqual(len(actual), len(cases))
        for case, got in zip(cases, actual):
            raw = {}
            params = {"full_demand_error": case["full"]}
            for role, prefix in model.ROLES.items():
                source = case[role]
                if source["configured"]:
                    raw[role] = source["value"]
                params[prefix + "_weight"] = source["weight"]
                params[prefix + "_offset"] = source["offset"]
            with self.subTest(case=case):
                self.assertEqual(got, model.calculate(raw, case["target"], params, case["fallback"]))

    def test_browser_aggregation_matches_python(self):
        import random

        html = (ROOT / "tools/room-demand-calculator.html").read_text(encoding="utf-8")
        script = re.search(r'<script id="calculator-model">([\s\S]*?)</script>', html).group(1)
        cases = []
        def add(values, weight):
            cases.append({
                "rooms": [{"enabled": enabled, "demand": demand} for enabled, demand in values],
                "weight": weight,
            })

        for values in (
            [], [(False, 100)], [(True, None)], [(True, 0)],
            [(True, 80), (True, 40), (True, 0)],
            [(True, 80), (False, 100), (True, None), (True, 0)],
            [(True, 0.1), (True, 0.2)], [(True, 0.2), (True, 0.3)],
            [(True, 99.9), (True, 100)],
        ):
            for weight in (0, 10.1, 50, 70, 100):
                add(values, weight)
        rng = random.Random(42)
        for _ in range(1000):
            add(
                [(rng.choice([True, True, False]),
                  rng.choice([None, rng.randint(0, 1000) / 10]))
                 for _ in range(rng.randint(0, 40))],
                rng.randint(0, 1000) / 10,
            )
        result = subprocess.run(
            ["node", "-e", script + '\nconsole.log(JSON.stringify(JSON.parse(require("fs").readFileSync(0,"utf8")).map(c=>calculateModels(c.rooms,c.weight))));'],
            input=json.dumps(cases), text=True, capture_output=True, check=True,
        )
        actual = json.loads(result.stdout)
        self.assertEqual(len(actual), len(cases))
        for case, got in zip(cases, actual):
            demands = {
                str(index): room["demand"]
                for index, room in enumerate(case["rooms"])
                if room["enabled"]
            }
            expected, _ = demand_models.calculate_models(
                demands, {"hybrid_max_weight": case["weight"]}
            )
            with self.subTest(case=case):
                self.assertEqual(got, expected)

    def test_browser_ui_script_syntax(self):
        html = (ROOT / "tools/room-demand-calculator.html").read_text(encoding="utf-8")
        scripts = re.findall(r"<script(?: [^>]*)?>([\s\S]*?)</script>", html)
        self.assertEqual(len(scripts), 2)
        subprocess.run(
            ["node", "--check"], input="\n".join(scripts), text=True,
            capture_output=True, check=True,
        )
