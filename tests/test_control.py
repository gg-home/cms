"""Independent control policy and model tests (no Home Assistant required)."""
import importlib
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

package = types.ModuleType('cms_policy_test')
package.__path__ = [str(Path(__file__).resolve().parents[1] / 'custom_components/cms')]
sys.modules[package.__name__] = package
c = importlib.import_module('cms_policy_test.control')
m = importlib.import_module('cms_policy_test.demand_models')
const = importlib.import_module('cms_policy_test.const')

class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.settings = c.settings_from({'rooms': [{'key':'bed'}]}) | {'thermostat':'climate.heat_pump','enabled':True}
        self.state = NS(state='heat', attributes={'current_temperature':24,'temperature':24,'min_temp':10,'max_temp':30,'target_temp_step':0.5,'supported_features':1})

    def test_upgrade_defaults(self):
        self.assertEqual(c.settings_from({}), c.DEFAULTS)
        self.assertFalse(c.settings_from({'rooms': [{'key':'bed'}]})['enabled'])
        self.assertEqual(c.settings_from({})['model'], 'max')
        self.assertEqual(const.hub_uid('heating_demand'), 'cms_heating_demand')
        self.assertEqual(const.uid({'key':'bed'}, 'heating_demand'), 'cms_bed_heating_demand')

    def test_sync_interval_defaults_and_validation(self):
        self.assertEqual(c.settings_from({'hub': {'enabled': True}})['sync_interval_minutes'], 1)
        self.assertEqual(c.settings_from({'hub': {'sync_interval_minutes': 10}})['sync_interval_minutes'], 10)
        for value in (1, 10, 10.0, 60):
            with self.subTest(value=value):
                self.assertIsNone(c.validate(self.settings | {'sync_interval_minutes': value}))
        for value in (0, 61, 1.5, None, True, 'bad', float('nan'), float('inf')):
            with self.subTest(value=value):
                self.assertEqual(c.validate(self.settings | {'sync_interval_minutes': value}), 'invalid_sync_interval')

    def test_models_all_available(self):
        values, valid = m.calculate_models({'a':100,'b':20,'c':0,'d':None},self.settings)
        self.assertEqual(valid,{'a':100,'b':20,'c':0})
        self.assertEqual(values,{'max':100,'average':40,'hybrid':82})
        self.assertEqual(m.calculate_models({'a':None},self.settings)[0],{k:None for k in m.MODELS})
        self.assertEqual(m.calculate_models({'a':0},self.settings)[0],{k:0 for k in m.MODELS})

    def test_hybrid_extremes_and_model_independence(self):
        demands={'a':100,'b':0}
        for weight,expected in [(0,50),(100,100)]:
            self.assertEqual(m.calculate_models(demands,self.settings | {'hybrid_max_weight':weight})[0]['hybrid'],expected)
        for model in m.MODELS:
            self.assertEqual(c.offset_for(50,self.settings | {'model':model}),1)

    def test_threshold_boundaries(self):
        for demand,offset in [(0,-1),(5,-1),(5.1,0),(24.9,0),(25,.5),(49.9,.5),(50,1),(74.9,1),(75,1.5),(100,1.5),(None,None)]:
            self.assertEqual(c.offset_for(demand,self.settings),offset)
        self.assertEqual(c.offset_for(100,self.settings | {'use_third_step':False}),1)

    def test_validation(self):
        self.assertIsNone(c.validate(self.settings))
        self.assertEqual(c.validate(self.settings | {'boost_1_at':5}), 'invalid_thresholds')
        self.assertEqual(c.validate(self.settings | {'boost_3_at':49}), 'invalid_thresholds')
        self.assertIsNone(c.validate(self.settings | {'boost_3_at':49,'use_third_step':False}))
        self.assertEqual(c.validate(self.settings | {'thermostat':None}), 'missing_thermostat')
        self.assertEqual(c.validate(self.settings | {'model':'missing'}), 'invalid_model')
        self.assertEqual(c.validate(self.settings | {'hybrid_max_weight':101}), 'invalid_weight')

    def test_reference_tracking(self):
        for demand,target in [(0,23),(10,24),(25,24.5),(50,25),(75,25.5)]:
            self.assertEqual(c.recommendation(demand,self.settings,self.state,'°C')[2],target)
        self.state.attributes['current_temperature']=23.5
        self.assertEqual(c.recommendation(10,self.settings,self.state,'°C')[2],23.5)
        self.assertEqual(c.target_for(23.75,0),24)
        self.assertEqual(c.target_for(24.1,.5),24.5)

    def test_no_write_conditions(self):
        self.assertEqual(c.recommendation(10,self.settings,self.state,'°C')[-1],'in_sync')
        self.assertEqual(c.recommendation(25,self.settings,self.state,'°C')[-1],'pending')
        self.assertEqual(c.recommendation(25,self.settings | {'enabled':False},self.state,'°C')[-1],'disabled')
        self.assertEqual(c.recommendation(None,self.settings,self.state,'°C')[-1],'demand_unavailable')
        self.assertEqual(c.recommendation(25,self.settings,None,'°C')[-1],'thermostat_unavailable')
        self.assertEqual(c.recommendation(25,self.settings,self.state,'°F')[-1],'unsupported_unit')
        self.state.state='off'
        self.assertEqual(c.recommendation(25,self.settings,self.state,'°C')[-1],'not_in_heat_mode')
        self.state.state='heat'
        for attr,val,status in [('supported_features',0,'unsupported_thermostat'),('max_temp',24,'target_out_of_range'),('target_temp_step',1,'unsupported_step'),('current_temperature',None,'reference_unavailable'),('temperature',None,'setpoint_unavailable')]:
            original=self.state.attributes[attr]
            self.state.attributes[attr]=val
            self.assertEqual(c.recommendation(25,self.settings,self.state,'°C')[-1],status)
            self.state.attributes[attr]=original
