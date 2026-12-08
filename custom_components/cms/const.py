"""CMS constants."""
from .demand_models import MODELS

DOMAIN = "cms"
PLATFORMS = ["sensor", "number", "binary_sensor"]
CIRCULATION_GLOBAL_KEYS = ("block_defrost", "block_dhw")
CIRCULATION_LEGACY_KEYS = ("allowed", "block_cold_water")
CIRCULATION_STATUS_ID = "cms_circulation_status"
ACTIVITY_ID = "cms_activity"
GLOBAL_ID = "cms_heating_demand"
HUB_KEYS = ("heating_demand", *(f"demand_{key}" for key in MODELS),
            "thermostat_offset", "thermostat_reference", "thermostat_target", "control_status")

def circuit_uid(pump):
    return f"cms_circulation_{pump.split('.', 1)[-1]}_allowed"


def circulation_keys(settings):
    """Keep shared-controller binary sensors only in shared-controller mode."""
    if "circuits" in settings:
        return CIRCULATION_GLOBAL_KEYS
    return CIRCULATION_GLOBAL_KEYS + CIRCULATION_LEGACY_KEYS


def circulation_entity_specs(settings):
    """Single inventory for creation, registry cleanup and conflict validation."""
    specs = [("binary_sensor", "cms_circulation_" + key)
             for key in circulation_keys(settings)]
    if "circuits" in settings:
        specs.append(("sensor", CIRCULATION_STATUS_ID))
        specs.extend(("binary_sensor", circuit_uid(pump)) for pump in settings.get("pumps", ()))
    return specs


def hub_uid(key):
    return GLOBAL_ID if key == "heating_demand" else f"cms_hub_{key}"

def uid(room, key):
    return f"cms_{room['key']}_{key}"
