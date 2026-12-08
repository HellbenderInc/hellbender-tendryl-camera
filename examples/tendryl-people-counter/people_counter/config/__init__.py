"""Configuration: one YAML or JSON file, validated at load and reloaded on change."""

from people_counter.config.loader import ConfigError, ConfigWatcher, load_config, parse_config
from people_counter.config.schema import Config

__all__ = ["Config", "ConfigError", "ConfigWatcher", "load_config", "parse_config"]
