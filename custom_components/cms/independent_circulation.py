"""Single serialized controller with a durable transaction for each secondary pump."""
import asyncio
from copy import deepcopy
import logging
from time import monotonic, time

from .circulation import CirculationController
from .circulation_policy import BLOCKERS, low_demand_blocker, permission, state_blocker, validate
from .circuit_policy import circuit_settings, recovery_blockers, temperature_enabled

_LOGGER = logging.getLogger(__name__)


def new_record(restore, *, phase="suspended", deadline=0, retry_after=0):
    return {"restore": restore, "phase": phase, "deadline": deadline, "retry_after": retry_after}


def valid_record(record):
    return (isinstance(record, dict) and isinstance(record.get("restore"), bool)
            and record.get("phase") in ("suspended", "starting", "stabilizing")
            and all(isinstance(record.get(k), (int, float)) and 0 <= record[k] < float("inf")
                    for k in ("deadline", "retry_after"))
            and (record["restore"] or record["phase"] == "suspended"))


def aggregate(values):
    """False wins, then unknown, then true (all circuits permitted)."""
    return False if False in values else None if None in values else True


class IndependentCirculationController(CirculationController):
    """Reuses serialized event scheduling; never runs alongside legacy pump control."""

    def __init__(self, runtime):
        super().__init__(runtime)
        self.records = {}
        self.managed = None
        self.circuits = {p: circuit_settings(self.settings, p) for p in self.settings["pumps"]}
        self.details = {p: {"allowed": None, "status": "initializing"} for p in self.circuits}
        self._clear_by_pump = {}
        self._last_dhw = None
        self._dhw_ready_at = 0

    def _source_entities(self):
        return ({self.settings[k] for k in ("defrost_sensor", "dhw_sensor", "recovery_sensor")
                 if self.settings[k]} | set(self.circuits)
                | {c["water_sensor"] for c in self.circuits.values() if c["water_sensor"]})

    def _sync_snapshot(self):
        # Compatibility attributes and configuration-edit guard, not actuator policy.
        self.snapshot = [p for p, r in self.records.items() if r["restore"]] if self.records else None
        self.snapshot_pumps = self.managed if self.records else None

    async def async_load(self):
        try:
            stored = await self.store.async_load()
            if not stored:
                return
            managed = stored.get("pumps")
            if "suspensions" in stored:
                records = stored["suspensions"]
                if not isinstance(records, dict) or any(not valid_record(r) for r in records.values()):
                    raise ValueError("Invalid circuit suspension records")
            else:
                saved = stored.get("snapshot")
                if saved is None:
                    return
                if (not isinstance(saved, list) or not isinstance(managed, list)
                        or not set(saved).issubset(managed)):
                    raise ValueError("Invalid legacy circulation snapshot")
                records = {p: new_record(p in saved) for p in managed}
            if records and (not isinstance(managed, list)
                            or any(not isinstance(p, str) or not p.startswith("switch.") for p in managed)
                            or not set(records).issubset(managed)):
                raise ValueError("Invalid saved circulation pump configuration")
            self.records = records
            self.managed = managed if records else None
            self._sync_snapshot()
        except Exception as err:
            self.storage_error = True
            self.error = str(err)
            self.status = "storage_error"
            self.runtime.activity.publish(f"Circulation storage error: {err}")

    async def _persist(self, pump, record):
        records = deepcopy(self.records)
        if record is None:
            records.pop(pump, None)
        else:
            records[pump] = record
        managed = list(self.circuits) if records else None
        # New format deliberately records partial suspensions; never write a misleading legacy snapshot.
        await self.store.async_save({"suspensions": records, "pumps": managed})
        self.records, self.managed = records, managed
        self._sync_snapshot()

    def _global(self):
        s = self.settings
        blocks = {key: state_blocker(s[key + "_sensor"], self._state(s[key + "_sensor"]),
                                    s[key + "_active"], s[key + "_inactive"])
                  for key in ("defrost", "dhw")}
        dhw = blocks["dhw"]
        if s["dhw_sensor"] and dhw is False and self._last_dhw is not False:
            self._dhw_ready_at = monotonic() + s["post_dhw_seconds"]
        self._last_dhw = dhw
        return blocks

    def _readings(self, pump):
        config = self.circuits[pump]
        local = self.runtime.read_sensor(config["water_sensor"])
        feed = self.runtime.read_sensor(self.settings["recovery_sensor"])
        return config, local, feed

    def _local(self, config, local):
        return {
            "cold_water": (None if local is None else local <= config["cold_stop"])
            if config["cold_enabled"] else False,
            "low_demand": low_demand_blocker(
                config["low_demand_enabled"], self.runtime.hub["enabled"],
                self.runtime.control_offset, self.runtime.control_status,
                local, config["residual_stop"]),
        }

    def _recovery(self, config, local, feed):
        return recovery_blockers(
            config, bool(self.settings["recovery_sensor"]), feed, local,
            self.runtime.hub["enabled"], self.runtime.control_offset, self.runtime.control_status,
        ) | {"post_dhw": monotonic() < self._dhw_ready_at}

    def _view(self, pump, blocks, status, local, feed, *, error=None):
        config = self.circuits[pump]
        allowed = permission(blocks)
        record = self.records.get(pump)
        recovery = self._recovery(config, local, feed)
        self.details[pump] = {
            "name": config["name"], "pump": pump, "allowed": allowed,
            "status": status, "active_blockers": [k for k, v in blocks.items() if v is True],
            "unknown_blockers": [k for k, v in blocks.items() if v is None],
            "blockers": blocks, "water_temperature": local, "recovery_temperature": feed,
            "recovery_blockers": self._global() | recovery,
            "minimum_restart_feed": config["restart_feed"],
            "cold_stop_temperature": config["cold_stop"] if config["cold_enabled"] else None,
            "residual_stop_temperature": config["residual_stop"] if config["low_demand_enabled"] else None,
            "previously_running": record["restore"] if record else None,
            "retry_after": record["retry_after"] if record else None,
            "last_error": error, "pump_state": self._state(pump),
        }
        active = tuple(self.details[pump]["active_blockers"])
        unknown = tuple(self.details[pump]["unknown_blockers"])
        self.runtime.activity.publish(
            f"{config['name']}: {status}; "
            + (", ".join(active + unknown) or "no active blockers")
            + f" (circuit {local}°C, feed {feed}°C)",
            key="circuit:" + pump, value=(status, active, unknown, error))

    async def _switch(self, pump, desired):
        if self._state(pump) not in ("on", "off"):
            return False
        if self._state(pump) != desired:
            # Recheck global inputs immediately before energizing a pump.
            if desired == "on" and permission(self._global()) is not True:
                return False
            async with asyncio.timeout(15):
                await self.hass.services.async_call(
                    "switch", "turn_" + desired, {"entity_id": pump}, blocking=True)
        return self._state(pump) == desired

    async def _stop_pump(self, pump, record, blocks, local, feed, *, failed=False):
        if record["phase"] != "suspended" or failed:
            record = new_record(record["restore"],
                                retry_after=time() + self.circuits[pump]["retry_seconds"]
                                if failed else record["retry_after"])
            await self._persist(pump, record)
        self._clear_by_pump.pop(pump, None)
        confirmed = await self._switch(pump, "off")
        self._view(pump, blocks, "suspended" if confirmed else "stopping", local, feed)
        if confirmed:
            self.runtime.activity.publish(
                f"{self.circuits[pump]['name']}: pump confirmed off",
                key="pump:" + pump, value="off")

    async def _reconcile_pump(self, pump):
        config, local, feed = self._readings(pump)
        global_blocks = self._global()
        local_blocks = self._local(config, local)
        blocks = global_blocks | local_blocks
        record = self.records.get(pump)
        state = self._state(pump)
        if not self.settings["enabled"]:
            self._clear_by_pump.pop(pump, None)
            self._view(pump, blocks, "disabled_snapshot_pending" if record else "monitor_only", local, feed)
            return
        if permission(global_blocks) is False:
            if record is None:
                if state not in ("on", "off"):
                    self._view(pump, blocks, "pump_state_unavailable", local, feed)
                    return
                record = new_record(state == "on")
                await self._persist(pump, record)
            await self._stop_pump(pump, record, blocks, local, feed)
            return
        if record is None:
            if permission(blocks) is False and state == "on":
                record = new_record(True)
                await self._persist(pump, record)
                # Reevaluate before stopping, since persistence yielded to the event loop.
                current, local, feed = self._readings(pump)
                blocks = self._global() | self._local(current, local)
                if permission(blocks) is False:
                    await self._stop_pump(pump, record, blocks, local, feed)
                else:
                    await self._persist(pump, None)
                    self._view(pump, blocks, "permitted" if permission(blocks) is True else "inputs_unavailable", local, feed)
            else:
                self._view(pump, blocks, "permitted" if permission(blocks) is True else
                           "inputs_unavailable" if permission(blocks) is None else "blocked", local, feed)
            return

        # Known global blockers always take precedence, including during stabilization.
        if permission(global_blocks) is None:
            self._clear_by_pump.pop(pump, None)
            if record["phase"] == "suspended" and state == "on":
                await self._stop_pump(pump, record, global_blocks | {"recovery_feed": None}, local, feed)
            else:
                self._view(pump, global_blocks, "inputs_unavailable", local, feed)
            return
        if not record["restore"]:
            # Never start a pump that was off before suspension.
            if state == "on" and permission(blocks) is False:
                await self._stop_pump(pump, record, blocks, local, feed)
                return
            await self._persist(pump, None)
            self._view(pump, blocks, "permitted" if permission(blocks) is True else "blocked", local, feed)
            return

        if record["phase"] == "starting":
            if state == "on":
                record = record | {"phase": "stabilizing", "deadline": time() + config["stabilization_seconds"]}
                await self._persist(pump, record)
            elif time() >= record["deadline"]:
                await self._stop_pump(pump, record, global_blocks | {"recovery_failed": True}, local, feed, failed=True)
                return
            else:
                self._view(pump, global_blocks, "starting", local, feed)
                return

        if record["phase"] == "stabilizing":
            if state == "off":
                # A confirmed running pump was manually turned off. Do not restart it.
                await self._persist(pump, None)
                self._view(pump, blocks, "manual_stop", local, feed)
                return
            # Do not let a cold heat source continue pumping during the grace period.
            # The higher restart threshold is deliberately not reapplied to avoid
            # oscillation from ordinary feed fluctuations after energizing a pump.
            if temperature_enabled(config):
                feed_too_cold = (feed is None or
                                 (config["cold_enabled"] and feed <= config["cold_stop"] + config["feed_margin"]))
                if config["low_demand_enabled"] and self.runtime.control_offset is not None and self.runtime.control_offset < 0:
                    feed_too_cold = feed_too_cold or feed is None or feed <= config["residual_stop"] + config["feed_margin"]
                if feed_too_cold:
                    await self._stop_pump(pump, record, global_blocks | {"recovery_feed": True}, local, feed, failed=True)
                    return
            if temperature_enabled(config) and time() < record["deadline"]:
                self._view(pump, global_blocks, "stabilizing", local, feed)
                return
            if state == "on" and permission(blocks) is True:
                await self._persist(pump, None)
                self._view(pump, blocks, "permitted", local, feed)
                self.runtime.activity.publish(
                    f"{config['name']}: circulation restored (circuit {local}°C, feed {feed}°C)",
                    key="pump:" + pump, value="on")
            else:
                await self._stop_pump(pump, record, blocks | {"recovery_failed": True}, local, feed, failed=True)
            return

        if state == "on":
            # Pending OFF or an external ON during suspension: finish stopping first.
            await self._stop_pump(pump, record, global_blocks | {"recovery_feed": True}, local, feed)
            return
        recovery = global_blocks | self._recovery(config, local, feed)
        if state != "off":
            self._clear_by_pump.pop(pump, None)
            self._view(pump, recovery | {"pump_unavailable": None}, "pump_state_unavailable", local, feed)
            return
        if permission(recovery) is not True:
            self._clear_by_pump.pop(pump, None)
            self._view(pump, recovery, "waiting_for_heat" if permission(recovery) is False else "inputs_unavailable", local, feed)
            return
        if time() < record["retry_after"]:
            self._clear_by_pump.pop(pump, None)
            self._view(pump, recovery | {"retry_cooldown": True}, "retry_cooldown", local, feed)
            return
        since = self._clear_by_pump.setdefault(pump, monotonic())
        if monotonic() - since < config["recovery_seconds"]:
            self._view(pump, recovery, "recovery_delay", local, feed)
            return
        # Record intent before the service call so a restart never loses ownership.
        await self._persist(pump, record | {"phase": "starting", "deadline": time() + 30})
        config, local, feed = self._readings(pump)
        recovery = self._global() | self._recovery(config, local, feed)
        if permission(recovery) is not True:
            await self._persist(pump, record)
            self._clear_by_pump.pop(pump, None)
            self._view(pump, recovery, "waiting_for_heat", local, feed)
            return
        if await self._switch(pump, "on"):
            await self._persist(pump, record | {"phase": "stabilizing",
                                               "deadline": time() + config["stabilization_seconds"]})
            self.runtime.activity.publish(f"{config['name']}: recovery started at feed {feed}°C")
            self._view(pump, recovery, "stabilizing", local, feed)
            if not temperature_enabled(config):
                self._dirty = True
        else:
            self._view(pump, recovery, "starting", local, feed)

    async def async_reconcile(self):
        try:
            self.water = self.runtime.read_sensor(self.settings["recovery_sensor"])
            if self.storage_error:
                self.status = "storage_error"
                self.allowed = None
                return
            if error := validate(self.settings):
                self.status, self.error, self.allowed = "invalid_configuration", error, None
                return
            if self.records and set(self.managed) != set(self.circuits):
                self.status = "snapshot_configuration_mismatch"
                self.error = "Configured pumps differ from the saved suspension; manual review required"
                self.allowed = None
                self.runtime.activity.publish(self.error, key="snapshot_mismatch", value=True)
                return
            self.error = None
            for pump in self.circuits:
                try:
                    await self._reconcile_pump(pump)
                except Exception as err:
                    self.error = str(err)
                    self._clear_by_pump.pop(pump, None)
                    _, local, feed = self._readings(pump)
                    self._view(pump, {"control_error": None}, "error", local, feed, error=str(err))
                    _LOGGER.warning("CMS circuit %s reconciliation failed: %s", pump, err)
            self.allowed = aggregate([d["allowed"] for d in self.details.values()])
            globals_now = self._global()
            self.blockers = globals_now | {
                key: (True if any(d.get("blockers", {}).get(key) is True for d in self.details.values())
                      else None if any(d.get("blockers", {}).get(key) is None for d in self.details.values())
                      else False)
                for key in BLOCKERS if key not in globals_now
            }
            if self.error:
                self.status = "error"
            elif not self.settings["enabled"]:
                self.status = "disabled_snapshot_pending" if self.records else "monitor_only"
            elif self.records:
                self.status = "independent_suspensions"
            else:
                self.status = "permitted" if self.allowed is True else "blocked" if self.allowed is False else "inputs_unavailable"
        finally:
            for listener in tuple(self.listeners):
                try:
                    listener()
                except Exception:
                    _LOGGER.exception("Unable to refresh circulation entity")


def create_circulation_controller(runtime):
    if "circuits" in runtime.entry.options.get("circulation", {}):
        return IndependentCirculationController(runtime)
    return CirculationController(runtime)
