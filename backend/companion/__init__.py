"""DeskPaws backend — the offline AI "brain" of the desktop companion.

The Electron app (the "body") spawns this package as a sidecar process and talks
to it over an authenticated WebSocket on 127.0.0.1. Everything here is designed
to run fully offline against a local Ollama instance.
"""

__version__ = "1.0.0"
APP_NAME = "DeskPaws"
