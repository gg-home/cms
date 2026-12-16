"""Pure circulation settings and blocker evaluation; no Home Assistant dependencies."""
BLOCKERS = ("defrost", "dhw")
STATE_SOURCE_DOMAINS = {
    "defrost": ("sensor", "binary_sensor"),
    "dhw": ("sensor", "binary_sensor", "switch"),
}
DEFAULTS = {
    "enabled": False, "pumps": [],
    "defrost_sensor": None, "defrost_active": "Defrost", "defrost_inactive": "Normal",
    "dhw_sensor": None, "dhw_active": "on", "dhw_inactive": "off",
    "mode_sensor": None,
}


def settings_from(options):
    raw = options.get("circulation", {})
    settings = {key: raw.get(key, default) for key, default in DEFAULTS.items()}
    # Preserve user-assigned circuit names, discard all old temperature rules.
    names = raw.get("circuits", {})
    settings["circuits"] = {
        pump: {"name": names.get(pump, {}).get("name") or pump.split(".")[-1]}
        for pump in settings["pumps"]
    }
    return settings


def validate(settings):
    pumps = settings["pumps"]
    if not isinstance(pumps, list) or len(set(pumps)) != len(pumps) or any(
        not isinstance(pump, str) or not pump.startswith("switch.") for pump in pumps
    ):
        return "invalid_pumps"
    if settings["enabled"] and not pumps:
        return "missing_circulation_configuration"
    if settings["mode_sensor"] and not settings["mode_sensor"].startswith("sensor."):
        return "invalid_circulation_source"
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
    return None


def state_blocker(configured, value, active, inactive):
    if not configured:
        return False
    if value == active:
        return True
    if value == inactive:
        return False
    return None


def permission(blockers):
    if any(value is True for value in blockers.values()):
        return False
    if any(value is None for value in blockers.values()):
        return None
    return True
