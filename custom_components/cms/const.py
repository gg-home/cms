"""CMS constants."""
from .demand_models import MODELS

DOMAIN = "cms"
PLATFORMS = ["sensor", "number", "binary_sensor"]
CIRCULATION_KEYS = ("allowed", "block_defrost", "block_dhw", "block_low_demand", "block_cold_water")
ACTIVITY_ID = "cms_activity"
GLOBAL_ID = "cms_heating_demand"
HUB_KEYS = ("heating_demand", *(f"demand_{key}" for key in MODELS),
            "thermostat_offset", "thermostat_reference", "thermostat_target", "control_status")

def circuit_uid(pump):
    return f"cms_circulation_{pump.split('.', 1)[-1]}_allowed"


def hub_uid(key):
    return GLOBAL_ID if key == "heating_demand" else f"cms_hub_{key}"

def uid(room, key):
    return f"cms_{room['key']}_{key}"
