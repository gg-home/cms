"""Single owner of secondary circulation pumps; durable suspension transaction."""
import asyncio
from datetime import timedelta
import logging
from time import monotonic

from homeassistant.core import callback
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval
from homeassistant.helpers.storage import Store

from .circulation_policy import (
    BLOCKERS, cold_blocker, low_demand_blocker, permission, settings_from,
    state_blocker, validate,
)

_LOGGER = logging.getLogger(__name__)


class CirculationController:
    def __init__(self, runtime):
        self.runtime = runtime
        self.hass = runtime.hass
        self.settings = settings_from(runtime.entry.options)
        self.store = Store(self.hass, 1, f"cms.{runtime.entry.entry_id}.circulation")
        self.snapshot = None
        self.snapshot_pumps = None
        self.storage_error = False
        self.blockers = dict.fromkeys(BLOCKERS)
        self.allowed = None
        self.status = "initializing"
        self.error = None
        self._reported_error = False
        self.water = None
        self._cold = None
        self._clear_since = None
        self._task = None
        self._dirty = False
        self._running = False
        self._unsubscribers = []
        self.listeners = set()

    def subscribe(self, listener):
        self.listeners.add(listener)
        return lambda: self.listeners.discard(listener)

    async def async_load(self):
        try:
            stored = await self.store.async_load()
            if stored is not None:
                saved = stored["snapshot"]
                if saved is not None and (
                    not isinstance(saved, list) or any(
                        not isinstance(pump, str) or not pump.startswith("switch.") for pump in saved
                    )
                ):
                    raise ValueError("Invalid circulation snapshot")
                managed = stored.get("pumps")
                if saved is not None and (
                    not isinstance(managed, list) or any(
                        not isinstance(pump, str) or not pump.startswith("switch.") for pump in managed
                    ) or not set(saved).issubset(managed)
                ):
                    raise ValueError("Invalid circulation snapshot pump configuration")
                self.snapshot = saved
                self.snapshot_pumps = managed if saved is not None else None
        except Exception as err:
            self.storage_error = True
            self.error = str(err)
            self.status = "storage_error"
            self.runtime.activity.publish(f"Circulation storage error: {err}")

    @callback
    def start(self):
        if self._running:
            return
        self._running = True
        sources = self._source_entities()
        if sources:
            self._unsubscribers.append(async_track_state_change_event(
                self.hass, sources, self._schedule))
        self._unsubscribers.append(self.runtime.subscribe(self._schedule))
        self._unsubscribers.append(async_track_time_interval(
            self.hass, self._schedule, timedelta(seconds=15)))
        self._schedule()

    def _source_entities(self):
        return {self.settings[key] for key in ("defrost_sensor", "dhw_sensor", "water_sensor")
                if self.settings[key]} | set(self.settings["pumps"])

    @callback
    def _schedule(self, *_):
        if not self._running:
            return
        self._dirty = True
        if self._task is None or self._task.done():
            self._task = self.hass.async_create_task(self._run())

    async def _run(self):
        while self._dirty and self._running:
            self._dirty = False
            await self.async_reconcile()

    async def async_stop(self):
        self._running = False
        for unsubscribe in self._unsubscribers:
            unsubscribe()
        self._unsubscribers.clear()
        if self._task is not None:
            await self._task

    def _state(self, entity_id):
        state = self.hass.states.get(entity_id) if entity_id else None
        return state.state if state else None

    def _evaluate(self):
        s = self.settings
        self.water = self.runtime.read_sensor(s["water_sensor"])
        for key in ("defrost", "dhw"):
            source = s[key + "_sensor"]
            self.blockers[key] = state_blocker(
                source, self._state(source), s[key + "_active"], s[key + "_inactive"])
        cold = cold_blocker(s["cold_enabled"], self.water, s["cold_stop"], s["cold_resume"], self._cold)
        if cold is not None:
            self._cold = cold
        self.blockers["cold_water"] = cold
        self.blockers["low_demand"] = low_demand_blocker(
            s["low_demand_enabled"], self.runtime.hub["enabled"],
            self.runtime.control_offset, self.runtime.control_status,
            self.water, s["residual_stop"])
        self.allowed = permission(self.blockers)
        if self.allowed is not True:
            self._clear_since = None
        elif self._clear_since is None:
            self._clear_since = monotonic()
        if any((s["defrost_sensor"], s["dhw_sensor"], s["cold_enabled"], s["low_demand_enabled"])):
            active = [k for k, v in self.blockers.items() if v is True]
            unknown = [k for k, v in self.blockers.items() if v is None]
            self.runtime.activity.publish(
                "Circulation decision: " + ("blocked by " + ", ".join(active) if active else
                    "inputs unavailable" if unknown else "permitted")
                + ("; unknown: " + ", ".join(unknown) if unknown else ""),
                key="circulation_decision", value=(tuple(active), tuple(unknown)))

    async def _save(self, snapshot):
        managed = list(self.settings["pumps"]) if snapshot is not None else None
        await self.store.async_save({"snapshot": snapshot, "pumps": managed})
        self.snapshot = snapshot
        self.snapshot_pumps = managed

    async def _command(self, pumps, desired):
        # Only send commands to entities whose current state is known and different.
        pending = [p for p in pumps if self._state(p) in ("on", "off")
                   and self._state(p) != desired]
        for pump in pending:
            # Re-evaluate immediately before each command, not just on the next event.
            self._evaluate()
            if desired == "on" and self.allowed is not True:
                return False
            if desired == "off" and self.allowed is not False:
                return False
            async with asyncio.timeout(15):
                await self.hass.services.async_call(
                    "switch", "turn_" + desired, {"entity_id": pump}, blocking=True)
        return all(self._state(p) == desired for p in pumps)

    async def async_reconcile(self):
        try:
            if error := validate(self.settings):
                self.allowed = None
                self.status = "invalid_configuration"
                self.error = error
                return
            self._evaluate()
            if self.storage_error:
                self.status = "storage_error"
                return
            self.error = None
            if not self.settings["enabled"]:
                self.status = "disabled_snapshot_pending" if self.snapshot is not None else "monitor_only"
                return
            pumps = self.settings["pumps"]
            if self.snapshot is not None and set(self.snapshot_pumps) != set(pumps):
                self.status = "snapshot_configuration_mismatch"
                self.error = "Configured pumps differ from the saved suspension; manual review required"
                self.runtime.activity.publish(self.error, key="snapshot_mismatch", value=True)
                return
            if self.allowed is False:
                if self.snapshot is None:
                    states = {p: self._state(p) for p in pumps}
                    if any(v not in ("on", "off") for v in states.values()):
                        self.status = "pump_state_unavailable"
                        return
                    await self._save([p for p, state in states.items() if state == "on"])
                    self.runtime.activity.publish("Circulation suspended; saved running pumps: "
                                                  + (", ".join(self.snapshot) or "none"))
                confirmed = await self._command(pumps, "off")
                self.status = "suspended" if confirmed else "stopping"
                if confirmed:
                    self.runtime.activity.publish("Secondary pumps confirmed off",
                                                  key="pump_outcome", value="off")
            elif self.allowed is None:
                self.status = "inputs_unavailable"
            elif self.snapshot is None:
                self.status = "permitted"
            elif monotonic() - self._clear_since < self.settings["recovery_seconds"]:
                self.status = "recovery_delay"
            else:
                confirmed = await self._command(self.snapshot, "on")
                if confirmed:
                    self._evaluate()
                    if self.allowed is not True:
                        self.status = "stopping"
                        self._dirty = True
                        return
                    await self._save(None)
                    self.runtime.activity.publish("Circulation restored; previous running pumps confirmed on",
                                                  key="pump_outcome", value="on")
                    self.status = "permitted"
                else:
                    self.status = "restoring"
        except Exception as err:
            self.error = str(err)
            self.status = "error"
            _LOGGER.warning("CMS circulation reconciliation failed: %s", err)
            self._reported_error = True
            self.runtime.activity.publish(f"Circulation control failed: {err}",
                                          key="circulation_error", value=str(err))
        finally:
            if self.error is None and self._reported_error:
                self.runtime.activity.publish("Circulation controller error cleared",
                                              key="circulation_error", value=None)
                self._reported_error = False
            for listener in tuple(self.listeners):
                try:
                    listener()
                except Exception:
                    _LOGGER.exception("Unable to refresh circulation entity")
