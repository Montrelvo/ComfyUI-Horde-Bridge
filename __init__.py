"""ComfyUI AI Horde Workers - discover Horde workers and use them as remote IMAGE / video compute stages."""
from .nodes import NODE_CLASS_MAPPINGS, NODE_DISPLAY_NAME_MAPPINGS, register_routes

register_routes()  # optional GET /horde/workers helper; silently skipped outside ComfyUI

WEB_DIRECTORY = "./web"  # frontend extension: web/horde_refresh.js

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS", "WEB_DIRECTORY"]
