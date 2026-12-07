"""Pure circulation settings and blocker evaluation; no Home Assistant dependencies."""
from .model import numeric
from .circuit_policy import validate_circuits

BLOCKERS = ("defrost", "dhw", "low_demand", "cold_water")
STATE_SOURCE_DOMAINS = {
    "defrost": ("sensor", "binary_sensor"),
    "dhw": ("sensor", "binary_sensor", "switch"),
}
DEFAULTS = {
    "enabled": False, "pumps": [],
    "defrost_sensor": None, "defrost_active": "Defrost", "defrost_inactive": "Normal",
    "dhw_sensor": None, "dhw_active": "on", "dhw_inactive": "off",
    "water_sensor": None, "cold_enabled": False, "cold_stop": 26.0, "cold_resume": 29.0,
    "low_demand_enabled": False, "residual_stop": 30.0, "recovery_seconds": 30,
    "recovery_sensor": None, "post_dhw_seconds": 120,
}


def settings_from(options):
    return DEFAULTS | dict(options.get("circulation", {}))


def validate(settings):
    pumps = settings["pumps"]
    if not isinstance(pumps, list) or len(set(pumps)) != len(pumps) or any(
        not isinstance(pump, str) or not pump.startswith("switch.") for pump in pumps
    ):
        return "invalid_pumps"
    if settings["enabled"] and (not pumps or ("circuits" not in settings and not any((
        settings["defrost_sensor"], settings["dhw_sensor"],
        settings["cold_enabled"], settings["low_demand_enabled"],
    )))):
        return "missing_circulation_configuration"
    for key, domains in STATE_SOURCE_DOMAINS.items():
        source = settings[key + "_sensor"]
        if source:
            if source in pumps:
                return "circulation_source_is_pump"
            if not isinstance(source, str) or source.split(".", 1)[0] not in domains:
                return "invalid_circulation_source"
            active, inactive = settings[key + "_active"], settings[key + "_inactive"]
            if (not active or not inactive or active == inactive
                    or any(v in ("unknown", "unavailable") for v in (active, inactive))):
                return "invalid_circulation_states"
    if "circuits" in settings:
        return validate_circuits(settings)
    if (settings["cold_enabled"] or settings["low_demand_enabled"]) and not settings["water_sensor"]:
        return "missing_water_sensor"
    stop, resume, residual, delay = (
        numeric(settings[k]) for k in ("cold_stop", "cold_resume", "residual_stop", "recovery_seconds")
    )
    if any(v is None for v in (stop, resume, residual, delay)):
        return "invalid_circulation_thresholds"
    if not (0 <= stop < resume <= 90 and 0 <= residual <= 90
            and 0 <= delay <= 600 and delay.is_integer()):
        return "invalid_circulation_thresholds"
    return None


def state_blocker(configured, value, active, inactive):
    if not configured:
        return False
    if value == active:
        return True
    if value == inactive:
        return False
    return None


def cold_blocker(enabled, water, stop, resume, previous):
    if not enabled:
        return False
    if water is None:
        return None
    if water <= stop:
        return True
    if water >= resume:
        return False
    # In the deadband after startup, require a confirmed warm reading.
    return True if previous is None else previous


def low_demand_blocker(enabled, hub_enabled, offset, status, water, residual_stop):
    if not enabled:
        return False
    if not hub_enabled or offset is None:
        return None
    if status not in ("in_sync", "pending"):
        return None
    if offset >= 0:
        return False
    if status != "in_sync" or water is None:
        return None
    return water <= residual_stop


def permission(blockers):
    if any(value is True for value in blockers.values()):
        return False
    if any(value is None for value in blockers.values()):
        return None
    return True
