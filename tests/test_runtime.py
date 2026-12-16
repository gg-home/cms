"""Exercise runtime using isolated substitutes, not HA Core."""
import importlib
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch
from copy import deepcopy
from datetime import timedelta

class RuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        package = types.ModuleType('cms_test')
        package.__path__ = [str(Path(__file__).resolve().parents[1] / 'custom_components/cms')]
        modules = {'cms_test': package}
        def module(name, **attrs):
            obj = types.ModuleType(name)
            obj.__dict__.update(attrs)
            modules[name] = obj
            return obj
        self.data = {}
        self.callbacks = []
        self.unsubscribed = False
        outer = self
        class Store:
            def __init__(self, hass, version, key): self.key = key
            async def async_load(self): return deepcopy(outer.data.get(self.key))
            async def async_save(self, data): outer.data[self.key] = deepcopy(data)
        class Registry:
            def async_get_entity_id(self, *args): return None
        def track(hass, sources, callback):
            outer.callbacks.append((sources, callback))
            def stop(): outer.unsubscribed = True
            return stop
        module('homeassistant')
        module('homeassistant.core', callback=lambda x: x)
        module('homeassistant.helpers')
        module('homeassistant.helpers.entity_registry', async_get=lambda hass: Registry())
        module('homeassistant.helpers.event', async_track_state_change_event=track, async_track_time_interval=lambda *args: lambda: None)
        module('homeassistant.helpers.storage', Store=Store)
        module('homeassistant.exceptions', HomeAssistantError=ValueError)
        self.patch = patch.dict(sys.modules, modules)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.runtime_class = importlib.import_module('cms_test.runtime').Runtime
        ns = types.SimpleNamespace
        self.states = {'sensor.air': ns(state='24.5',attributes={'unit_of_measurement':'°C'}),
                       'sensor.floor': ns(state='23.75',attributes={'unit_of_measurement':'°C'}),
                       'climate.bed': ns(state='heat', attributes={'temperature':24,'current_temperature':24})}
        self.hass = ns(states=self.states, config=ns(units=ns(temperature_unit='°C')))
        self.entry = ns(entry_id='test', options={'rooms':[{'key':'bed','name':'Bed','area_id':'bed','climate':'climate.bed','air':'sensor.air','floor':'sensor.floor'}]})
    async def test_updates_persistence_and_unsubscribe(self):
        runtime = self.runtime_class(self.hass, self.entry)
        await runtime.async_start()
        self.assertEqual(runtime.results['bed']['room_temperature'], 24.11)
        self.assertEqual(runtime.global_value, 0)
        self.assertEqual(self.callbacks[0][0], {'sensor.air','sensor.floor','climate.bed'})
        updates=[]
        unsubscribe=runtime.subscribe(lambda: updates.append(runtime.global_value))
        self.states['climate.bed'].attributes['temperature']=25
        self.callbacks[0][1](None)
        self.assertEqual(runtime.global_value,59.3)
        await runtime.async_set_parameter('bed','full_demand_error',2)
        self.assertEqual(runtime.global_value,44.5)
        self.assertEqual(len(updates),2)
        unsubscribe()
        runtime.stop()
        self.assertTrue(self.unsubscribed)
        new_runtime=self.runtime_class(self.hass,self.entry)
        await new_runtime.async_start()
        self.assertEqual(new_runtime.params['bed']['full_demand_error'],2)
        self.assertEqual(new_runtime.global_value,44.5)
        with self.assertRaises(ValueError): await new_runtime.async_set_parameter('bed','full_demand_error',0)
        new_runtime.stop()
    async def test_sensor_failure_and_room_removal(self):
        runtime=self.runtime_class(self.hass,self.entry)
        await runtime.async_start()
        self.states['sensor.air'].state='unavailable'
        self.states['sensor.floor'].state='unknown'
        self.callbacks[0][1](None)
        self.assertIsNone(runtime.global_value)
        self.assertEqual(runtime.room_demands,{})
        runtime.stop()
        self.entry.options={'rooms':[]}
        empty=self.runtime_class(self.hass,self.entry)
        await empty.async_start()
        self.assertEqual(empty.params,{})
        self.assertIsNone(empty.global_value)
        self.assertEqual(self.data['cms.test.parameters'],{})
    async def test_upgrade_preserves_existing_room_parameters(self):
        self.data['cms.test.parameters']={'bed':{'full_demand_error':2.5,'convector_air_weight':2,'convector_air_offset':0.4,'floor_surface_weight':1.7,'floor_surface_offset':-0.2}}
        before=deepcopy(self.data)
        runtime=self.runtime_class(self.hass,self.entry)
        await runtime.async_start()
        self.assertEqual(self.data,before)
        self.assertEqual(runtime.params['bed'],before['cms.test.parameters']['bed'])
        self.assertEqual(runtime.hub['model'],'max')
        self.assertFalse(runtime.hub['enabled'])
        self.assertEqual(runtime.global_value,runtime.model_values['max'])
        runtime.stop()

    async def test_upgrade_retains_previously_imported_room_and_hub(self):
        self.entry.options['rooms'][0]['initial'] = {'full_demand_error': 2.2, 'floor_surface_weight': 1.8}
        self.entry.options['hub'] = {'model': 'hybrid', 'hybrid_max_weight': 55, 'stop_at': 8, 'boost_1_at': 30, 'enabled': True, 'thermostat': 'climate.heat_pump'}
        before = deepcopy(self.entry.options)
        self.data['cms.test.parameters'] = {'bed': {'full_demand_error': 2.6}}
        runtime = self.runtime_class(self.hass, self.entry)
        await runtime.async_start()
        self.assertEqual(self.entry.options, before)
        self.assertEqual(runtime.rooms['bed'], before['rooms'][0])
        self.assertEqual(runtime.params['bed']['full_demand_error'], 2.6)
        self.assertEqual(runtime.params['bed']['floor_surface_weight'], 1.8)
        for key, value in before['hub'].items():
            self.assertEqual(runtime.hub[key], value)
        runtime.stop()

    async def test_control_service_and_failures(self):
        ns=types.SimpleNamespace
        self.entry.options['hub']={'thermostat':'climate.heat_pump','enabled':True}
        self.states['climate.heat_pump']=ns(state='heat',attributes={'temperature':24,'current_temperature':24,'min_temp':10,'max_temp':30,'target_temp_step':0.5,'supported_features':1})
        calls=[]
        async def call(domain,service,data,blocking):
            calls.append((domain,service,dict(data),blocking))
            self.states['climate.heat_pump'].attributes['temperature']=data['temperature']
        self.hass.services=ns(async_call=call)
        runtime=self.runtime_class(self.hass,self.entry)
        await runtime.async_start()
        self.assertIn('climate.heat_pump',self.callbacks[0][0])
        await runtime.async_apply_control()
        self.assertEqual(calls,[('climate','set_temperature',{'entity_id':'climate.heat_pump','temperature':23.0},True)])
        self.assertEqual(runtime.control_status,'in_sync')
        await runtime.async_apply_control()
        self.assertEqual(len(calls),1)
        self.states['climate.heat_pump'].attributes['current_temperature']=23.5
        await runtime.async_apply_control()
        self.assertEqual(calls[-1][2]['temperature'],22.5)
        self.states['climate.bed'].attributes['temperature']=25
        await runtime.async_apply_control()
        self.assertEqual(calls[-1][2]['temperature'],24.5)
        self.states['sensor.air'].state='unavailable'
        self.states['sensor.floor'].state='unavailable'
        await runtime.async_apply_control()
        self.assertEqual(runtime.control_status,'demand_unavailable')
        self.assertEqual(len(calls),3)
        runtime.stop()

    async def test_model_switch_and_disabled_control(self):
        ns=types.SimpleNamespace
        self.entry.options['rooms'].append({'key':'room_b','name':'Room B','area_id':'room_b','climate':'climate.room_b'})
        self.states['climate.room_b']=ns(state='heat',attributes={'temperature':25,'current_temperature':23})
        self.states['climate.heat_pump']=ns(state='heat',attributes={'temperature':24,'current_temperature':24,'min_temp':10,'max_temp':30,'target_temp_step':0.5,'supported_features':1})
        self.entry.options['hub']={'thermostat':'climate.heat_pump','enabled':False,'model':'average','stop_at':10,'boost_1_at':20,'boost_2_at':60,'boost_3_at':90}
        runtime=self.runtime_class(self.hass,self.entry)
        await runtime.async_start()
        self.assertEqual(runtime.model_values,{'max':100,'average':50,'hybrid':85})
        self.assertEqual(runtime.global_value,50)
        self.assertEqual(runtime.control_target,24.5)
        self.assertEqual(runtime.control_status,'disabled')
        await runtime.async_apply_control() # no service registry in mock: any write would fail
        self.assertIsNone(runtime.control_error)
        runtime.stop()
        self.entry.options['hub']['model']='hybrid'
        runtime=self.runtime_class(self.hass,self.entry)
        await runtime.async_start()
        self.assertEqual(runtime.global_value,85)
        self.assertEqual(runtime.control_target,25)
        self.assertEqual(runtime.hub['boost_2_at'],60)
        runtime.stop()

    async def test_feedback_guard(self):
        self.entry.options['hub']={'thermostat':'climate.bed','enabled':True}
        runtime=self.runtime_class(self.hass,self.entry)
        await runtime.async_start()
        self.assertEqual(runtime.control_status,'invalid_configuration')
        await runtime.async_apply_control()
        self.assertIsNone(runtime.control_error)
        runtime.stop()

    async def test_configured_sync_interval(self):
        import asyncio
        ns = types.SimpleNamespace
        self.hass.async_create_task = asyncio.create_task
        self.states['climate.heat_pump'] = ns(state='heat', attributes={'temperature':24,'current_temperature':24,'min_temp':10,'max_temp':30,'target_temp_step':0.5,'supported_features':1})
        for options, minutes in [({}, 1), ({'sync_interval_minutes': 10}, 10), ({'sync_interval_minutes': 60}, 60)]:
            with self.subTest(minutes=minutes):
                self.entry.options['hub'] = {'thermostat':'climate.heat_pump','enabled':True} | options
                self.states['climate.heat_pump'].attributes['temperature'] = 24
                self.states['climate.bed'].attributes['temperature'] = 24
                calls = []
                async def call(domain, service, data, blocking):
                    calls.append(data['temperature'])
                    self.states['climate.heat_pump'].attributes['temperature'] = data['temperature']
                self.hass.services = ns(async_call=call)
                runtime = self.runtime_class(self.hass, self.entry)
                await runtime.async_start()
                with patch('cms_test.runtime.async_track_time_interval') as track:
                    runtime.start_control()
                    track.assert_called_once_with(self.hass, runtime._control_tick, timedelta(minutes=minutes))
                    await runtime.control_task
                    self.assertEqual(calls, [23])  # Immediate initial synchronization.
                    self.states['climate.bed'].attributes['temperature'] = 25
                    self.callbacks[-1][1](None)
                    self.assertEqual(runtime.control_target, 25)
                    self.assertEqual(calls, [23])  # Recalculation does not write.
                    track.call_args.args[1](None)
                    await runtime.control_task
                    self.assertEqual(calls, [23, 25])
                    await runtime.async_stop_control()
                    track.return_value.assert_called_once_with()
                runtime.stop()

    async def test_periodic_controller_lifecycle_and_retry(self):
        import asyncio
        ns=types.SimpleNamespace
        self.entry.options['hub']={'thermostat':'climate.heat_pump','enabled':True}
        self.states['climate.heat_pump']=ns(state='heat',attributes={'temperature':24,'current_temperature':24,'min_temp':10,'max_temp':30,'target_temp_step':0.5,'supported_features':1})
        self.hass.async_create_task=asyncio.create_task
        calls=[]
        async def call(domain,service,data,blocking):
            calls.append(data['temperature'])
            if len(calls)==1:
                raise ValueError('temporary failure')
            self.states['climate.heat_pump'].attributes['temperature']=data['temperature']
        self.hass.services=ns(async_call=call)
        runtime=self.runtime_class(self.hass,self.entry)
        await runtime.async_start()
        with self.assertLogs('cms_test.runtime',level='WARNING'):
            runtime.start_control()
            await runtime.control_task
        self.assertEqual(runtime.control_error,'temporary failure')
        self.assertEqual(runtime.control_status,'pending')
        runtime._control_tick(None)
        await runtime.control_task
        self.assertEqual(calls,[23,23])
        self.assertEqual(runtime.control_status,'in_sync')
        self.assertIsNone(runtime.control_error)
        await runtime.async_stop_control()
        self.assertIsNone(runtime.control_unsubscribe)
        runtime.stop()

    async def test_diagnostic_sources_do_not_change_demand(self):
        room = self.entry.options["rooms"][0]
        room["convector_water"] = "sensor.water"
        room["floor_mean_water"] = "sensor.floor_water"
        self.states["sensor.water"] = types.SimpleNamespace(
            state="38", attributes={"unit_of_measurement": "°C"}
        )
        runtime = self.runtime_class(self.hass, self.entry)
        await runtime.async_start()
        self.assertEqual(
            self.callbacks[0][0],
            {"climate.bed", "sensor.air", "sensor.floor", "sensor.water", "sensor.floor_water"},
        )
        self.assertEqual(runtime.results["bed"]["convector_water_temperature"], 38)
        self.assertIsNone(runtime.results["bed"]["floor_mean_water_temperature"])
        self.states["sensor.water"].state = "45"
        self.callbacks[0][1](None)
        self.assertEqual(runtime.results["bed"]["convector_water_temperature"], 45)
        self.assertEqual(runtime.results["bed"]["room_temperature"], 24.11)
        self.assertEqual(runtime.global_value, 0)
        runtime.stop()

    async def test_registry_renamed_demand_entity_is_preserved(self):
        runtime = self.runtime_class(self.hass, self.entry)
        registry = types.SimpleNamespace(
            async_get_entity_id=lambda *args: "sensor.custom_bed_demand"
        )
        with patch("cms_test.runtime.er.async_get", return_value=registry):
            await runtime.async_start()
            self.assertEqual(runtime.room_demands, {"sensor.custom_bed_demand": 0})
            self.states["climate.bed"].attributes["temperature"] = 25
            runtime.refresh()
            self.assertEqual(runtime.room_demands, {"sensor.custom_bed_demand": 59.3})
            self.assertEqual(runtime.global_value, 59.3)
        runtime.stop()

    async def test_failed_parameter_save_preserves_runtime_and_storage(self):
        runtime = self.runtime_class(self.hass, self.entry)
        await runtime.async_start()
        before = deepcopy(runtime.params)
        stored = deepcopy(self.data)
        updates = []
        runtime.subscribe(lambda: updates.append(runtime.global_value))
        with patch.object(runtime.store, "async_save", side_effect=OSError("disk error")):
            with self.assertRaises(OSError):
                await runtime.async_set_parameter("bed", "full_demand_error", 2)
        self.assertEqual(runtime.params, before)
        self.assertEqual(self.data, stored)
        self.assertEqual(updates, [])
        runtime.stop()

    async def _circulation_fixture(self, **overrides):
        ns = types.SimpleNamespace
        pumps = ["switch.l0_pump", "switch.l1_pump", "switch.l2_pump"]
        for pump, state in zip(pumps, ("on", "off", "on")):
            self.states[pump] = ns(state=state, attributes={})
        self.states["sensor.defrost"] = ns(state="Normal", attributes={})
        self.states["binary_sensor.dhw"] = ns(state="off", attributes={})
        self.states["sensor.supply"] = ns(state="32", attributes={"unit_of_measurement": "°C"})
        self.entry.options["circulation"] = {
            "enabled": True, "pumps": pumps, "defrost_sensor": "sensor.defrost",
            "dhw_sensor": "binary_sensor.dhw", "water_sensor": "sensor.supply",
            "recovery_seconds": 0,
        } | overrides
        calls = []

        async def call(domain, service, data, blocking):
            self.assertEqual(domain, "switch")
            calls.append((service, data["entity_id"]))
            self.states[data["entity_id"]].state = service.removeprefix("turn_")

        self.hass.services = ns(async_call=call)
        runtime = self.runtime_class(self.hass, self.entry)
        await runtime.async_start()
        self.addCleanup(runtime.stop)
        cls = importlib.import_module("cms_test.circulation").CirculationController
        controller = cls(runtime)
        await controller.async_load()
        return runtime, controller, pumps, calls

    async def test_circulation_overlap_and_restart_preserve_original_pumps(self):
        runtime, controller, pumps, calls = await self._circulation_fixture()
        await controller.async_reconcile()
        self.assertTrue(controller.allowed)
        self.assertEqual(calls, [])
        self.states["binary_sensor.dhw"].state = "on"
        await controller.async_reconcile()
        self.assertEqual(controller.snapshot, [pumps[0], pumps[2]])
        self.assertEqual(self.data["cms.test.circulation"]["snapshot"], controller.snapshot)
        self.assertEqual(calls, [("turn_off", pumps[0]), ("turn_off", pumps[2])])
        self.assertEqual(controller.status, "suspended")
        self.states["sensor.defrost"].state = "Defrost"
        await controller.async_reconcile()
        self.states["sensor.defrost"].state = "Normal"
        await controller.async_reconcile()
        self.assertFalse(controller.allowed)
        self.assertEqual(len(calls), 2)
        restarted = type(controller)(runtime)
        await restarted.async_load()
        await restarted.async_reconcile()
        self.assertEqual(restarted.snapshot, [pumps[0], pumps[2]])
        self.states["binary_sensor.dhw"].state = "off"
        await restarted.async_reconcile()
        self.assertEqual(calls[-2:], [("turn_on", pumps[0]), ("turn_on", pumps[2])])
        self.assertEqual(self.states[pumps[1]].state, "off")
        self.assertIsNone(restarted.snapshot)
        self.assertIsNone(self.data["cms.test.circulation"]["snapshot"])

    async def test_circulation_unknown_and_confirmation(self):
        runtime, controller, pumps, calls = await self._circulation_fixture()
        self.states["sensor.defrost"].state = "Defrost"
        await controller.async_reconcile()
        self.states["sensor.defrost"].state = "unavailable"
        await controller.async_reconcile()
        self.assertIsNone(controller.allowed)
        self.assertEqual(controller.status, "inputs_unavailable")
        self.assertEqual(len(calls), 2)
        self.states["sensor.defrost"].state = "Normal"
        self.states[pumps[0]].state = "unavailable"
        await controller.async_reconcile()
        self.assertEqual(controller.status, "restoring")
        self.assertIsNotNone(controller.snapshot)
        self.states[pumps[0]].state = "off"
        await controller.async_reconcile()
        self.assertEqual(controller.status, "permitted")
        self.assertIsNone(controller.snapshot)
        self.assertEqual([self.states[p].state for p in pumps], ["on", "off", "on"])

    async def test_circulation_monitor_only_and_empty_snapshot(self):
        runtime, controller, pumps, calls = await self._circulation_fixture(enabled=False)
        self.states["sensor.defrost"].state = "Defrost"
        await controller.async_reconcile()
        self.assertFalse(controller.allowed)
        self.assertEqual(controller.status, "monitor_only")
        self.assertEqual(calls, [])
        controller.settings["enabled"] = True
        for pump in pumps:
            self.states[pump].state = "off"
        await controller.async_reconcile()
        self.assertEqual(controller.snapshot, [])
        self.states["sensor.defrost"].state = "Normal"
        await controller.async_reconcile()
        self.assertIsNone(controller.snapshot)
        self.assertEqual(calls, [])

    async def test_circulation_storage_failure_does_not_stop_without_snapshot(self):
        runtime, controller, pumps, calls = await self._circulation_fixture()
        self.states["sensor.defrost"].state = "Defrost"
        with patch.object(controller.store, "async_save", side_effect=OSError("disk failure")):
            with self.assertLogs("cms_test.circulation", level="WARNING"):
                await controller.async_reconcile()
        self.assertEqual(controller.status, "error")
        self.assertEqual(calls, [])
        self.assertIsNone(controller.snapshot)
        await controller.async_reconcile()
        self.assertEqual(controller.status, "suspended")
        self.assertEqual(len(calls), 2)

    async def test_circulation_cold_water_recovery_delay(self):
        runtime, controller, pumps, calls = await self._circulation_fixture(
            cold_enabled=True, recovery_seconds=30)
        self.states["sensor.supply"].state = "26"
        with patch("cms_test.circulation.monotonic", return_value=100):
            await controller.async_reconcile()
        self.states["sensor.supply"].state = "28"
        await controller.async_reconcile()
        self.assertFalse(controller.allowed)
        self.states["sensor.supply"].state = "29"
        with patch("cms_test.circulation.monotonic", return_value=200):
            await controller.async_reconcile()
        self.assertEqual(controller.status, "recovery_delay")
        with patch("cms_test.circulation.monotonic", return_value=229):
            await controller.async_reconcile()
        self.assertEqual(len(calls), 2)
        with patch("cms_test.circulation.monotonic", return_value=230):
            await controller.async_reconcile()
        self.assertEqual(len(calls), 4)
        self.assertIsNone(controller.snapshot)

    async def test_circulation_rejects_changed_pump_list_after_restart(self):
        runtime, controller, pumps, calls = await self._circulation_fixture()
        self.states["sensor.defrost"].state = "Defrost"
        await controller.async_reconcile()
        self.states["sensor.defrost"].state = "Normal"
        self.entry.options["circulation"]["pumps"] = [pumps[0], pumps[2]]
        restarted = type(controller)(runtime)
        await restarted.async_load()
        await restarted.async_reconcile()
        self.assertEqual(restarted.status, "snapshot_configuration_mismatch")
        self.assertEqual(len(calls), 2)

    async def test_cms_activity_suppresses_duplicate_decisions(self):
        runtime, controller, pumps, calls = await self._circulation_fixture()
        self.states["sensor.defrost"].state = "Defrost"
        await controller.async_reconcile()
        history = deepcopy(runtime.activity.history)
        await controller.async_reconcile()
        self.assertEqual(runtime.activity.history, history)
        self.states["sensor.defrost"].state = "Normal"
        await controller.async_reconcile()
        self.assertTrue(any("Circulation restored" in item["message"]
                            for item in runtime.activity.history))

    async def _independent_fixture(self, *, post_dhw=0, stability=0, grace=15,
                                   cold_enabled=True, legacy_snapshot=False):
        runtime, legacy, pumps, calls = await self._circulation_fixture()
        ns = types.SimpleNamespace
        self.states["sensor.feed"] = ns(state="32", attributes={"unit_of_measurement": "°C"})
        for idx in range(3):
            self.states[f"sensor.floor_water_{idx}"] = ns(
                state="31", attributes={"unit_of_measurement": "°C"})
        if legacy_snapshot:
            self.states["sensor.defrost"].state = "Defrost"
            await legacy.async_reconcile()
        settings = self.entry.options["circulation"]
        settings.update(recovery_sensor="sensor.feed", post_dhw_seconds=post_dhw,
                        circuits={pump: {
                            "name": f"L{idx}", "water_sensor": f"sensor.floor_water_{idx}",
                            "cold_enabled": cold_enabled,
                            "restart_feed": 31, "feed_margin": 1, "recovery_seconds": stability,
                            "stabilization_seconds": grace, "retry_seconds": 60,
                        } for idx, pump in enumerate(pumps)})
        cls = importlib.import_module("cms_test.independent_circulation").IndependentCirculationController
        controller = cls(runtime)
        await controller.async_load()
        return runtime, controller, pumps, calls

    async def test_independent_local_stop_and_stagnant_water_recovery(self):
        runtime, controller, pumps, calls = await self._independent_fixture()
        self.states["sensor.floor_water_0"].state = "26"
        self.states["sensor.feed"].state = "30"
        with patch("cms_test.independent_circulation.time", return_value=1000):
            await controller.async_reconcile()
            self.assertEqual(calls, [("turn_off", pumps[0])])
            self.assertEqual(self.states[pumps[2]].state, "on")
            self.assertFalse(controller.details[pumps[0]]["allowed"])
            self.assertTrue(controller.details[pumps[2]]["allowed"])
            await controller.async_reconcile()
            self.assertEqual(controller.details[pumps[0]]["status"], "waiting_for_heat")
            self.states["sensor.feed"].state = "32"
            await controller.async_reconcile()
            self.assertEqual(calls[-1], ("turn_on", pumps[0]))
            self.assertEqual(controller.details[pumps[0]]["status"], "stabilizing")
            self.assertEqual(self.states[pumps[1]].state, "off")
            await controller.async_reconcile()
            self.assertEqual(len(calls), 2)  # Stagnant cold sample during the grace period.
        self.states["sensor.floor_water_0"].state = "30"
        with patch("cms_test.independent_circulation.time", return_value=1016):
            await controller.async_reconcile()
        self.assertNotIn(pumps[0], controller.records)
        self.assertTrue(controller.allowed)
        self.assertEqual([self.states[p].state for p in pumps], ["on", "off", "on"])

    async def test_independent_global_overlap_hot_dhw_and_stability(self):
        runtime, controller, pumps, calls = await self._independent_fixture(post_dhw=120, stability=30)
        clock = "cms_test.independent_circulation.monotonic"
        self.states["sensor.defrost"].state = "Defrost"
        self.states["binary_sensor.dhw"].state = "on"
        self.states["sensor.feed"].state = "54"
        with patch(clock, return_value=100):
            await controller.async_reconcile()
        self.assertEqual(calls, [("turn_off", pumps[0]), ("turn_off", pumps[2])])
        self.assertFalse(controller.records[pumps[1]]["restore"])
        self.states["sensor.defrost"].state = "Normal"
        with patch(clock, return_value=200):
            await controller.async_reconcile()
        self.assertEqual(len(calls), 2)
        self.states["binary_sensor.dhw"].state = "off"
        with patch(clock, return_value=250):
            await controller.async_reconcile()
        with patch(clock, return_value=369):
            await controller.async_reconcile()
        self.assertEqual(len(calls), 2)
        self.states["sensor.feed"].state = "32"
        with patch(clock, return_value=370):
            await controller.async_reconcile()
        with patch(clock, return_value=399):
            await controller.async_reconcile()
        self.assertEqual(len(calls), 2)
        with patch(clock, return_value=400):
            await controller.async_reconcile()
        self.assertEqual(calls[-2:], [("turn_on", pumps[0]), ("turn_on", pumps[2])])
        self.assertEqual(self.states[pumps[1]].state, "off")
        # A new defrost overrides even the local stabilization period.
        self.states["sensor.defrost"].state = "Defrost"
        await controller.async_reconcile()
        self.assertEqual(calls[-2:], [("turn_off", pumps[0]), ("turn_off", pumps[2])])
        self.assertTrue(controller.records[pumps[0]]["restore"])

    async def test_independent_failed_recovery_cooldown_survives_restart(self):
        runtime, controller, pumps, calls = await self._independent_fixture()
        self.states["sensor.floor_water_0"].state = "26"
        clock = "cms_test.independent_circulation.time"
        with patch(clock, return_value=1000):
            await controller.async_reconcile()
            await controller.async_reconcile()
        self.assertEqual(calls, [("turn_off", pumps[0]), ("turn_on", pumps[0])])
        with patch(clock, return_value=1016):
            await controller.async_reconcile()
        self.assertEqual(calls[-1], ("turn_off", pumps[0]))
        self.assertEqual(controller.records[pumps[0]]["retry_after"], 1076)
        restarted = type(controller)(runtime)
        await restarted.async_load()
        self.assertEqual(restarted.records, controller.records)
        with patch(clock, return_value=1050):
            await restarted.async_reconcile()
        self.assertEqual(len(calls), 3)
        self.assertEqual(restarted.details[pumps[0]]["status"], "retry_cooldown")
        with patch(clock, return_value=1076):
            await restarted.async_reconcile()
        self.assertEqual(calls[-1], ("turn_on", pumps[0]))

    async def test_repeated_cold_trials_back_off_per_pump_across_reload(self):
        runtime, controller, pumps, calls = await self._independent_fixture()
        pump = pumps[0]
        self.states["sensor.floor_water_0"].state = "25"
        clock = "cms_test.independent_circulation.time"
        now = 1000
        with patch(clock, return_value=now):
            await controller.async_reconcile()
            await controller.async_reconcile()
        for delay in (60, 900, 1800, 3600, 3600):
            now += 16
            with patch(clock, return_value=now):
                await controller.async_reconcile()
            self.assertEqual(controller.records[pump]["retry_after"], now + delay)
            controller = type(controller)(runtime)
            await controller.async_load()
            now += delay
            with patch(clock, return_value=now - 1):
                await controller.async_reconcile()
            self.assertEqual(self.states[pump].state, "off")
            with patch(clock, return_value=now):
                await controller.async_reconcile()
            self.assertEqual(self.states[pump].state, "on")
            self.assertTrue(all(target == pump for _, target in calls))
        self.states["sensor.floor_water_0"].state = "30"
        with patch(clock, return_value=now + 16):
            await controller.async_reconcile()
        self.assertNotIn(pump, controller.records)

    async def test_independent_legacy_snapshot_migration_preserves_off_pump(self):
        runtime, controller, pumps, calls = await self._independent_fixture(legacy_snapshot=True)
        self.assertEqual(controller.snapshot, [pumps[0], pumps[2]])
        self.assertFalse(controller.records[pumps[1]]["restore"])
        self.states["sensor.defrost"].state = "Normal"
        self.states["sensor.feed"].state = "30"
        await controller.async_reconcile()
        self.assertEqual(len(calls), 2)
        self.states["sensor.feed"].state = "32"
        with patch("cms_test.independent_circulation.time", return_value=1000):
            await controller.async_reconcile()
        self.assertEqual(calls[-2:], [("turn_on", pumps[0]), ("turn_on", pumps[2])])
        with patch("cms_test.independent_circulation.time", return_value=1016):
            await controller.async_reconcile()
        self.assertEqual(controller.records, {})
        self.assertEqual(self.data["cms.test.circulation"]["suspensions"], {})
        self.assertEqual(self.states[pumps[1]].state, "off")

    async def test_independent_monitor_only_and_manual_stop_during_trial(self):
        runtime, controller, pumps, calls = await self._independent_fixture()
        self.states["sensor.floor_water_0"].state = "26"
        controller.settings["enabled"] = False
        await controller.async_reconcile()
        self.assertEqual(calls, [])
        self.assertFalse(controller.details[pumps[0]]["allowed"])
        controller.settings["enabled"] = True
        await controller.async_reconcile()
        await controller.async_reconcile()
        self.assertEqual(calls[-1], ("turn_on", pumps[0]))
        self.states[pumps[0]].state = "off"
        await controller.async_reconcile()
        self.assertNotIn(pumps[0], controller.records)
        await controller.async_reconcile()
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.states[pumps[0]].state, "off")

    async def test_independent_storage_failure_does_not_stop_without_snapshot(self):
        runtime, controller, pumps, calls = await self._independent_fixture()
        self.states["sensor.defrost"].state = "Defrost"
        with patch.object(controller.store, "async_save", side_effect=OSError("disk failure")):
            with self.assertLogs("cms_test.independent_circulation", level="WARNING"):
                await controller.async_reconcile()
        self.assertEqual(calls, [])
        self.assertEqual(controller.records, {})
        await controller.async_reconcile()
        self.assertEqual(calls, [("turn_off", pumps[0]), ("turn_off", pumps[2])])
        self.assertEqual(controller.status, "independent_suspensions")

    async def test_independent_unknown_global_never_starts_pump(self):
        runtime, controller, pumps, calls = await self._independent_fixture()
        self.states["sensor.defrost"].state = "Defrost"
        await controller.async_reconcile()
        self.states["sensor.defrost"].state = "unavailable"
        self.states["sensor.feed"].state = "54"
        await controller.async_reconcile()
        self.assertEqual(len(calls), 2)
        self.assertIsNone(controller.allowed)

    async def test_independent_circulation_ignores_heating_demand_and_preserves_temperature_recovery(self):
        runtime, controller, pumps, calls = await self._independent_fixture()
        runtime.hub["enabled"] = True
        runtime.control_offset = -1
        runtime.control_status = "in_sync"
        self.states["sensor.floor_water_0"].state = "29"
        await controller.async_reconcile()
        self.assertEqual(calls, [])
        runtime.control_status = "pending"
        await controller.async_reconcile()
        self.assertEqual(calls, [])
        self.states["sensor.floor_water_0"].state = "26"
        self.states["sensor.feed"].state = "30"
        await controller.async_reconcile()
        self.assertEqual(calls, [("turn_off", pumps[0])])
        self.assertIn("cold_water", controller.details[pumps[0]]["active_blockers"])
        self.states["sensor.floor_water_0"].state = "unavailable"
        self.states["sensor.feed"].state = "32"
        await controller.async_reconcile()
        self.assertEqual(len(calls), 1)
        self.states["sensor.floor_water_0"].state = "26"
        self.states["sensor.feed"].state = "unavailable"
        await controller.async_reconcile()
        self.assertEqual(len(calls), 1)
        self.states["sensor.feed"].state = "32"
        await controller.async_reconcile()
        self.assertEqual(calls[-1], ("turn_on", pumps[0]))
