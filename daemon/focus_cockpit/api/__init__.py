"""FastAPI application, WebSocket manager, and demo dataset for Focus Cockpit."""

from focus_cockpit.api.app import ConnectionManager, app, build_state_snapshot, create_app
from focus_cockpit.api.demo import seed_demo_data

__all__ = [
    "ConnectionManager",
    "app",
    "build_state_snapshot",
    "create_app",
    "seed_demo_data",
]
