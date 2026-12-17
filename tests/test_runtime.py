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

    async def test_heating_watchdog_tracks_running_pumps_across_reload(self):
        runtime, controller, pumps, calls = await self._circulation_fixture(mode_sensor="sensor.mode")
        mode = self.states["sensor.mode"] = types.SimpleNamespace(state="Heating")
        await controller.async_reconcile()
        self.states[pumps[0]].state = "off"
        controller = type(controller)(runtime)
        await controller.async_load()
        for value in ("Unknown", "unavailable"):
            mode.state = value
            await controller.async_reconcile()
            self.assertEqual(calls, [])
        mode.state = "Heating"
        await controller.async_reconcile()
        self.assertEqual(calls, [("turn_on", pumps[0])])
        mode.state = "Stop"
        await controller.async_reconcile()
        self.assertEqual(self.states[pumps[2]].state, "on")
        self.states[pumps[0]].state = "off"
        mode.state = "Heating"
        await controller.async_reconcile()
        self.assertEqual(len(calls), 1)

    async def test_operating_mode_dhw_overlap_and_cold_pump_upgrade(self):
        runtime, controller, pumps, calls = await self._circulation_fixture(
            mode_sensor="sensor.mode", cold_enabled=True, cold_stop=30)
        self.states["sensor.supply"].state = "20"
        mode = self.states["sensor.mode"] = types.SimpleNamespace(state="Heating")
        await controller.async_reconcile()
        self.assertFalse(calls)
        mode.state = "Hot Water"
        await controller.async_reconcile()
        self.assertEqual(controller.snapshot, [pumps[0], pumps[2]])
        self.states["sensor.defrost"].state = "Defrost"
        mode.state = "Heating"
        await controller.async_reconcile()
        self.assertEqual(len(calls), 2)
        self.states["sensor.defrost"].state = "Normal"
        await controller.async_reconcile()
        self.assertEqual(calls[2:], [("turn_on", pumps[0]), ("turn_on", pumps[2])])

    async def test_migrate_partial_independent_snapshot(self):
        runtime, controller, pumps, calls = await self._circulation_fixture()
        self.states[pumps[0]].state = "off"
        self.data["cms.test.circulation"] = {"pumps": pumps, "suspensions": {
            pumps[0]: {"restore": True}, pumps[1]: {"restore": False}}}
        await controller.async_load()
        await controller.async_reconcile()
        self.assertEqual(calls, [("turn_on", pumps[0])])

    async def _water_fixture(self, enabled=True):
        self.entry.options["rooms"][0].update(convector_water="sensor.water",
            water_source="sensor.water", water_protection=enabled)
        self.states["sensor.water"] = types.SimpleNamespace(state="27", attributes={"unit_of_measurement":"°C"})
        runtime = self.runtime_class(self.hass, self.entry)
        await runtime.async_start()
        self.addCleanup(runtime.stop)
        cls = importlib.import_module("cms_test.room_water").RoomWaterController
        controller = cls(runtime)
        await controller.async_load()
        calls = []
        async def service(domain, action, data, blocking):
            self.assertEqual(domain, "climate")
            calls.append(action)
            state = self.states[data["entity_id"]]
            if action == "set_hvac_mode":
                state.state = data["hvac_mode"]
                state.attributes.pop("temperature", None)
            else:
                state.attributes["temperature"] = data["temperature"]
        self.hass.services = types.SimpleNamespace(async_call=service)
        return runtime, controller, calls

    async def test_water_pause_demand_hysteresis_reload_and_target(self):
        runtime, controller, calls = await self._water_fixture()
        demand = runtime.results["bed"]["heating_demand"]
        await controller.async_reconcile()
        self.assertEqual(self.states["climate.bed"].state, "off")
        controller = type(controller)(runtime)
        await controller.async_load()
        self.assertEqual(runtime.results["bed"]["heating_demand"], demand)
        for value in ("unavailable", "27.9"):
            self.states["sensor.water"].state = value
            await controller.async_reconcile()
            self.assertEqual(calls, ["set_hvac_mode"])
        self.states["sensor.water"].state = "28"
        await controller.async_reconcile()
        self.assertEqual(self.states["climate.bed"].state, "heat")
        self.assertEqual(self.states["climate.bed"].attributes["temperature"], 24)
        self.assertFalse(controller.saved)

    async def test_already_off_room_never_started(self):
        runtime, controller, calls = await self._water_fixture()
        self.states["climate.bed"].state = "off"
        await controller.async_reconcile()
        self.states["sensor.water"].state = "32"
        await controller.async_reconcile()
        self.assertFalse(calls)

    async def test_missing_sensor_and_disabled_room_inert(self):
        runtime, controller, calls = await self._water_fixture(False)
        await controller.async_reconcile()
        runtime.rooms["bed"].pop("convector_water")
        runtime.rooms["bed"]["water_protection"] = True
        controller = type(controller)(runtime)
        await controller.async_load()
        await controller.async_reconcile()
        self.assertFalse(calls)

    async def test_remove_protection_releases_owned_pause(self):
        runtime, controller, calls = await self._water_fixture()
        await controller.async_reconcile()
        runtime.rooms["bed"]["water_protection"] = False
        controller = type(controller)(runtime)
        await controller.async_load()
        await controller.async_reconcile()
        self.assertEqual(self.states["climate.bed"].state, "heat")

    async def test_partial_snapshot_then_defrost_retains_other_running_pump(self):
        runtime, controller, pumps, calls = await self._circulation_fixture()
        self.states[pumps[0]].state = "off"
        self.data["cms.test.circulation"] = {"pumps": pumps, "suspensions": {
            pumps[0]: {"restore": True}}}
        await controller.async_load()
        self.states["sensor.defrost"].state = "Defrost"
        await controller.async_reconcile()
        self.assertEqual(controller.snapshot, [pumps[0], pumps[2]])
        self.states["sensor.defrost"].state = "Normal"
        await controller.async_reconcile()
        self.assertEqual(calls, [("turn_off", pumps[2]), ("turn_on", pumps[0]), ("turn_on", pumps[2])])

    async def test_unavailable_switch_does_not_block_others(self):
        runtime, controller, pumps, calls = await self._circulation_fixture()
        self.states[pumps[0]].state = "unavailable"
        self.states["sensor.defrost"].state = "Defrost"
        await controller.async_reconcile()
        self.assertEqual(calls, [("turn_off", pumps[2])])
        self.states[pumps[0]].state = "on"
        await controller.async_reconcile()
        self.assertEqual(controller.snapshot, [pumps[0], pumps[2]])

    async def test_device_water_controls_for_existing_room(self):
        room = self.entry.options["rooms"][0]
        controls = importlib.import_module("cms_test.room_water").water_controls
        self.assertEqual(list(controls(room)), [])
        room["floor_mean_water"] = "sensor.floor"
        self.assertEqual(list(controls(room)), [("switch", "water_protection"),
                                               ("number", "water_minimum")])
        runtime, controller, calls = await self._water_fixture(False)
        room = runtime.rooms["bed"]
        self.assertIn(("select", "water_source"), list(controls(room)))
        self.hass.config_entries = types.SimpleNamespace(
            async_update_entry=lambda entry, options: setattr(entry, "options", options))
        room.pop("water_source")
        self.entry.options["rooms"][0].pop("water_source")
        controller.configure(room, "water_minimum", 26.5)
        controller.configure(room, "water_protection", True)
        await controller.async_reconcile()
        self.assertFalse(calls)
        controller.configure(room, "water_source", "sensor.floor")
        await controller.async_reconcile()
        self.assertEqual(self.states["climate.bed"].state, "off")
        restored = self.runtime_class(self.hass, self.entry)
        self.assertEqual(restored.rooms["bed"], room)
        self.assertEqual(room["water_minimum"], 26.5)
        controller.configure(room, "water_protection", False)
        await controller.async_reconcile()
        self.assertEqual(self.states["climate.bed"].state, "heat")

    async def test_water_controls_reject_shared_climate_and_unknown_source(self):
        runtime, controller, calls = await self._water_fixture(False)
        room = runtime.rooms["bed"]
        self.entry.options["rooms"].append(dict(room, key="other"))
        with self.assertRaises(ValueError):
            controller.configure(room, "water_protection", True)
        with self.assertRaises(ValueError):
            controller.configure(room, "water_source", "sensor.other")
        self.assertFalse(room["water_protection"])
        self.assertFalse(calls)
