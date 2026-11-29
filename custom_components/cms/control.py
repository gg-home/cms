"""Pure hub control policy; thresholds are independent of the demand model."""
from decimal import Decimal, ROUND_HALF_UP
from .model import numeric
from .demand_models import MODELS

MIN_SYNC_INTERVAL_MINUTES = 1
MAX_SYNC_INTERVAL_MINUTES = 60
# Home Assistant's single target-temperature feature bit. Keep policy HA-free.
TARGET_TEMPERATURE_FEATURE = 1
TEMPERATURE_TOLERANCE = 1e-6

DEFAULTS = {
    'model': 'max', 'hybrid_max_weight': 70,
    'enabled': False, 'thermostat': None,
    'stop_at': 5, 'boost_1_at': 25, 'boost_2_at': 50, 'boost_3_at': 75,
    'use_third_step': True,
    'sync_interval_minutes': MIN_SYNC_INTERVAL_MINUTES,
}


def settings_from(options):
    return DEFAULTS | dict(options.get('hub', {}))


def validate(settings):
    if settings['model'] not in MODELS:
        return 'invalid_model'
    weight = numeric(settings['hybrid_max_weight'])
    if weight is None or not 0 <= weight <= 100:
        return 'invalid_weight'
    thresholds = [numeric(settings[k]) for k in ('stop_at', 'boost_1_at', 'boost_2_at', 'boost_3_at')]
    active = thresholds if settings['use_third_step'] else thresholds[:3]
    if any(v is None or not 0 <= v <= 100 for v in thresholds) or any(
        a >= b for a, b in zip(active, active[1:])
    ):
        return 'invalid_thresholds'
    interval = numeric(settings['sync_interval_minutes'])
    if (
        isinstance(settings['sync_interval_minutes'], bool)
        or interval is None
        or not interval.is_integer()
        or not MIN_SYNC_INTERVAL_MINUTES <= interval <= MAX_SYNC_INTERVAL_MINUTES
    ):
        return 'invalid_sync_interval'
    if settings['enabled'] and not settings['thermostat']:
        return 'missing_thermostat'
    return None


def offset_for(demand, settings):
    if demand is None:
        return None
    if demand <= settings['stop_at']:
        return -1.0
    if settings['use_third_step'] and demand >= settings['boost_3_at']:
        return 1.5
    if demand >= settings['boost_2_at']:
        return 1.0
    if demand >= settings['boost_1_at']:
        return 0.5
    return 0.0


def target_for(current, offset):
    if current is None or offset is None:
        return None
    # Snap reference + offset to the nearest 0.5°C, ties upwards.
    doubled = Decimal(str(current)) * 2 + Decimal(str(offset)) * 2
    return float(doubled.quantize(Decimal('1'), rounding=ROUND_HALF_UP) / 2)


def _unsupported_step(step, target, low):
    """Check the existing half-degree and thermostat grid constraints."""
    return step is not None and (
        step <= 0
        or abs(0.5 / step - round(0.5 / step)) > TEMPERATURE_TOLERANCE
        or abs((target - low) / step - round((target - low) / step))
        > TEMPERATURE_TOLERANCE
    )


def recommendation(demand, settings, state, unit):
    """Return offset, reference, recommended target, and eligibility status.

    The control is deliberately Celsius-only; never change HVAC mode or force
    an out-of-range target. A missing state never becomes a zero demand.
    """
    offset = offset_for(demand, settings)
    if not settings['thermostat']:
        return offset, None, None, 'not_configured'
    if unit != '°C':
        return offset, None, None, 'unsupported_unit'
    if state is None or state.state in ('unknown', 'unavailable'):
        return offset, None, None, 'thermostat_unavailable'
    attrs = state.attributes
    current = numeric(attrs.get('current_temperature'))
    if current is None:
        return offset, None, None, 'reference_unavailable'
    if demand is None:
        return offset, current, None, 'demand_unavailable'
    target = target_for(current, offset)
    if state.state != 'heat':
        return offset, current, target, 'not_in_heat_mode'
    features = numeric(attrs.get('supported_features'))
    if features is None or not (int(features) & TARGET_TEMPERATURE_FEATURE):
        return offset, current, target, 'unsupported_thermostat'
    low, high = numeric(attrs.get('min_temp')), numeric(attrs.get('max_temp'))
    if low is None or high is None or not low <= target <= high:
        return offset, current, target, 'target_out_of_range'
    step = numeric(attrs.get('target_temp_step'))
    if _unsupported_step(step, target, low):
        return offset, current, target, 'unsupported_step'
    actual = numeric(attrs.get('temperature'))
    if actual is None:
        return offset, current, target, 'setpoint_unavailable'
    if not settings['enabled']:
        return offset, current, target, 'disabled'
    return offset, current, target, 'in_sync' if abs(actual - target) < TEMPERATURE_TOLERANCE else 'pending'
