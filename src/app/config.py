"""Compatibility facade for application configuration."""

from .core.config import Settings, env_value, load_settings

__all__ = ["Settings", "env_value", "load_settings"]
