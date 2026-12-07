"""Configuration and pure recovery policy for independent secondary circuits."""
from .model import numeric

CIRCUIT_DEFAULTS = {
    "name": "", "water_sensor": None,
    "cold_enabled": False, "cold_stop": 26.0,
    "low_demand_enabled": False, "residual_stop": 30.0,
    "restart_feed": 31.0, "feed_margin": 1.0,
    "recovery_seconds": 60, "stabilization_seconds": 180, "retry_seconds": 300,
}


def circuit_settings(settings, pump):
    """Import legacy settings as editable defaults without changing legacy mode."""
    if "circuits" not in settings:
        return CIRCUIT_DEFAULTS | {
            "name": pump.split(".", 1)[-1],
            "water_sensor": settings["water_sensor"],
            "cold_enabled": settings["cold_enabled"],
            "cold_stop": settings["cold_stop"],
            "low_demand_enabled": settings["low_demand_enabled"],
            "residual_stop": settings["residual_stop"],
            "restart_feed": settings["cold_resume"] if settings["cold_enabled"] else 31.0,
            "recovery_seconds": settings["recovery_seconds"],
        }
    configured = settings.get("circuits")
    saved = configured.get(pump, {}) if isinstance(configured, dict) else {}
    return CIRCUIT_DEFAULTS | {"name": pump.split(".", 1)[-1]} | (saved if isinstance(saved, dict) else {})


def independent_settings(settings):
    """Switch to independent mode explicitly, preserving previously configured values."""
    return settings | {"circuits": {pump: circuit_settings(settings, pump)
                                    for pump in settings["pumps"]}}


def temperature_enabled(circuit):
    return circuit["cold_enabled"] or circuit["low_demand_enabled"]


def validate_circuits(settings):
    if "circuits" not in settings:
        return None
    if (not isinstance(settings["circuits"], dict)
            or set(settings["circuits"]) != set(settings["pumps"])
            or any(not isinstance(value, dict) for value in settings["circuits"].values())):
        return "invalid_circuits"
    source = settings.get("recovery_sensor")
    if source and (not isinstance(source, str) or not source.startswith("sensor.")):
        return "invalid_circulation_source"
    settle = numeric(settings["post_dhw_seconds"])
    if settle is None or not settle.is_integer() or not 0 <= settle <= 900:
        return "invalid_circulation_thresholds"
    for pump in settings["pumps"]:
        circuit = circuit_settings(settings, pump)
        if not isinstance(circuit["name"], str) or not circuit["name"].strip():
            return "invalid_circuit_name"
        if temperature_enabled(circuit) and not (source and circuit["water_sensor"]):
            return "missing_circuit_temperature"
        if circuit["water_sensor"] and (
            not isinstance(circuit["water_sensor"], str) or not circuit["water_sensor"].startswith("sensor.")
        ):
            return "invalid_circulation_source"
        for key, low, high in (("cold_stop", 0, 90), ("residual_stop", 0, 90),
                               ("restart_feed", 0, 90), ("feed_margin", 0, 10),
                               ("recovery_seconds", 0, 600), ("stabilization_seconds", 15, 1800),
                               ("retry_seconds", 30, 3600)):
            value = numeric(circuit[key])
            if value is None or not low <= value <= high or (key.endswith("_seconds") and not value.is_integer()):
                return "invalid_circulation_thresholds"
        if circuit["cold_enabled"] and circuit["restart_feed"] <= circuit["cold_stop"]:
            return "invalid_circulation_thresholds"
    if settings["enabled"] and not any((
        settings["defrost_sensor"], settings["dhw_sensor"],
        any(temperature_enabled(circuit_settings(settings, p)) for p in settings["pumps"]),
    )):
        return "missing_circulation_configuration"
    return None


def recovery_blockers(circuit, feed_configured, feed, local, hub_enabled, offset, status):
    """Recovery uses the heat source, not the stagnant circuit temperature.

    Require a known local sensor if temperature protection is configured; a cold
    but valid local value does not prevent a recovery trial. Low-demand recovery
    must have enough source heat to exceed the local residual threshold.
    """
    if temperature_enabled(circuit) and local is None:
        return {"recovery_feed": None}
    if not feed_configured:
        return {"recovery_feed": None if temperature_enabled(circuit) else False}
    if feed is None:
        return {"recovery_feed": None}
    minimum = circuit["restart_feed"]
    if circuit["cold_enabled"]:
        minimum = max(minimum, circuit["cold_stop"] + circuit["feed_margin"])
    result = {"recovery_feed": feed < minimum}
    if circuit["low_demand_enabled"]:
        if not hub_enabled or offset is None or status not in ("in_sync", "pending"):
            result["low_demand"] = None
        elif offset < 0:
            result["low_demand"] = (feed <= circuit["residual_stop"] + circuit["feed_margin"]
                                    if status == "in_sync" else None)
        else:
            result["low_demand"] = False
    return result
