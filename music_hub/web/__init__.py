"""Web layer: FastAPI app exposing health and status."""

from .server import create_web_app, render_dashboard

__all__ = ["create_web_app", "render_dashboard"]
