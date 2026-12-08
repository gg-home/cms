"""Read-only controller diagnostics shared by legacy and independent entities."""


def circulation_diagnostics(controller):
    """Preserve the previous aggregate entity's useful diagnostic attributes."""
    return {
        "active_blockers": [k for k, v in controller.blockers.items() if v is True],
        "unknown_blockers": [k for k, v in controller.blockers.items() if v is None],
        "control_enabled": controller.settings["enabled"],
        "status": controller.status,
        "saved_pumps": controller.snapshot,
        "snapshot_pumps": controller.snapshot_pumps,
        "water_temperature": controller.water,
        "last_error": controller.error,
        "circuits": getattr(controller, "details", {}),
    }
