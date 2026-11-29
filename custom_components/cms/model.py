"""Pure CMS calculations, independent of Home Assistant."""
from math import isfinite

ROLES = {"air": "convector_air", "floor": "floor_surface"}
# min, max, default, unit
PARAMETERS = {"full_demand_error": (0.5, 3.0, 1.5, "°C"),
              "convector_air_weight": (0, 5, 1.0, None),
              "convector_air_offset": (-3, 3, 0.0, "°C"),
              "floor_surface_weight": (0, 5, 1.1, None),
              "floor_surface_offset": (-3, 3, 0.0, "°C")}

def numeric(value):
    try:
        result = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return result if isfinite(result) else None

def temperature(value, unit):
    value = numeric(value)
    if value is None:
        return None
    if unit == "°C":
        return value
    if unit == "°F":
        return (value - 32) * 5 / 9
    if unit == "K":
        return value - 273.15
    return None

def parameter_value(key, value):
    lo, hi, default, _ = PARAMETERS[key]
    value = numeric(value)
    return round(value, 1) if value is not None and lo <= value <= hi else default

def parameter_keys(room):
    keys = ["full_demand_error"]
    for role, prefix in ROLES.items():
        if room.get(role):
            keys.extend([prefix + "_weight", prefix + "_offset"])
    return keys

def sensor_keys(room):
    return [role + "_temperature" for role in ROLES if room.get(role)] + ["room_temperature", "temperature_error", "heating_demand"]

def calculate(raw, target, params, fallback=None):
    """Fallback is used only if no explicit sources are configured."""
    weighted = total = 0.0
    count = 0
    for role, value in raw.items():
        prefix = ROLES[role]
        weight = params[prefix + "_weight"]
        if value is not None and weight > 0:
            weighted += (value + params[prefix + "_offset"]) * weight
            total += weight
            count += 1
    if not raw and fallback is not None:
        weighted, total, count = fallback, 1.0, 1
    room = round(weighted / total, 2) if total > 0 else None
    error = round(target - room, 2) if room is not None and target is not None else None
    demand = round(max(0, min(100, error / params["full_demand_error"] * 100)), 1) if error is not None else None
    return {"room_temperature": room, "temperature_error": error, "heating_demand": demand,
            "available_sensor_count": count, "total_weight": round(total, 2), "target_temperature": target}

def aggregate(demands):
    valid = {key: value for key, value in demands.items() if value is not None}
    return max(valid.values(), default=None), valid
