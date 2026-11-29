"""Independent demand model registry. Models accept valid room demands and settings."""
from statistics import mean


def maximum(values, settings):
    return max(values)


def average(values, settings):
    return mean(values)


def hybrid(values, settings):
    alpha = settings['hybrid_max_weight'] / 100
    return alpha * max(values) + (1 - alpha) * mean(values)


# Add a model here; the selector and diagnostic sensors are generated from this registry.
MODELS = {
    'max': ('Maximum', maximum),
    'average': ('Average', average),
    'hybrid': ('Hybrid', hybrid),
}


def calculate_models(demands, settings):
    valid = {key: value for key, value in demands.items() if value is not None}
    values = tuple(valid.values())
    return {key: round(fn(values, settings), 1) if values else None
            for key, (_, fn) in MODELS.items()}, valid
