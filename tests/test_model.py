"""Calculation tests; run with python -m unittest discover -s tests -v."""
import importlib.util
from pathlib import Path
import unittest

path = Path(__file__).resolve().parents[1] / 'custom_components/cms/model.py'
spec = importlib.util.spec_from_file_location('cms_model', path)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
P = {key: definition[2] for key, definition in m.PARAMETERS.items()}

class ModelTests(unittest.TestCase):
    def test_weighted_air_and_floor(self):
        result = m.calculate({'air': 24.5, 'floor': 23.75}, 24, P)
        self.assertEqual(result['room_temperature'], 24.11)
        self.assertEqual(result['temperature_error'], -0.11)
        self.assertEqual(result['heating_demand'], 0)
        self.assertEqual(result['available_sensor_count'], 2)
        self.assertEqual(result['total_weight'], 2.1)

    def test_documented_room_demand_example(self):
        result = m.calculate({"air": 20, "floor": 22}, 21.8, P)
        self.assertEqual(result["room_temperature"], 21.05)
        self.assertEqual(result["temperature_error"], 0.75)
        self.assertEqual(result["heating_demand"], 50)

    def test_single_air_sensor(self):
        result = m.calculate({'air': 22.5}, 23.25, P)
        self.assertEqual(result['heating_demand'], 50)

    def test_offset(self):
        result = m.calculate({'air': 20}, 22, P | {'convector_air_offset': 1})
        self.assertEqual(result['room_temperature'], 21)
        self.assertEqual(result['heating_demand'], 66.7)

    def test_max_demand(self):
        self.assertEqual(m.calculate({'air': 19}, 23, P)['heating_demand'], 100)

    def test_one_sensor_unavailable(self):
        result = m.calculate({'air': None, 'floor': 23}, 24, P)
        self.assertEqual(result['room_temperature'], 23)
        self.assertEqual(result['available_sensor_count'], 1)

    def test_all_sensors_unavailable(self):
        result = m.calculate({'air': None, 'floor': None}, 24, P, fallback=20)
        self.assertIsNone(result['room_temperature'])
        self.assertIsNone(result['heating_demand'])

    def test_zero_weight(self):
        result = m.calculate({'air': 22}, 24, P | {'convector_air_weight': 0}, fallback=20)
        self.assertIsNone(result['heating_demand'])

    def test_fallback_only_when_no_source(self):
        self.assertEqual(m.calculate({}, 24, P, fallback=23)['heating_demand'], 66.7)
        self.assertIsNone(m.calculate({}, 24, P)['heating_demand'])

    def test_no_target(self):
        result = m.calculate({'air': 22}, None, P)
        self.assertEqual(result['room_temperature'], 22)
        self.assertIsNone(result['heating_demand'])

    def test_invalid_numeric(self):
        for value in ('unknown', 'unavailable', float('nan'), float('inf'), None):
            self.assertIsNone(m.numeric(value))

    def test_temperature_conversion(self):
        self.assertAlmostEqual(m.temperature(77, '°F'), 25)
        self.assertAlmostEqual(m.temperature(298.15, 'K'), 25)
        self.assertIsNone(m.temperature(24, '%'))
        self.assertIsNone(m.temperature(24, None))

    def test_parameter_bounds(self):
        self.assertEqual(m.parameter_value('full_demand_error', 0), 1.5)
        self.assertEqual(m.parameter_value('floor_surface_weight', None), 1.1)
        self.assertEqual(m.parameter_value('convector_air_offset', '-0.5'), -0.5)

    def test_aggregation(self):
        self.assertEqual(m.aggregate({'a': 20, 'b': 90, 'c': None}), (90, {'a': 20, 'b': 90}))
        self.assertEqual(m.aggregate({'a': 0}), (0, {'a': 0}))
        self.assertEqual(m.aggregate({'a': None}), (None, {}))
        self.assertEqual(m.aggregate({}), (None, {}))

    def test_entity_sets(self):
        self.assertEqual(len(m.sensor_keys({'air': 'a', 'floor': 'b'})), 5)
        self.assertEqual(len(m.parameter_keys({'air': 'a', 'floor': 'b'})), 5)
        self.assertEqual(len(m.sensor_keys({})), 3)
        self.assertEqual(m.parameter_keys({}), ['full_demand_error'])

if __name__ == '__main__':
    unittest.main()
