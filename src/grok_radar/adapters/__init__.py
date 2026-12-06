"""Adapter factory. The example command does not use this; it forces mock."""

from __future__ import annotations

from grok_radar.adapters.grok_cli import GrokCliAdapter
from grok_radar.adapters.mock import MockAdapter
from grok_radar.adapters.xai_api import XaiApiAdapter
from grok_radar.config import Config
from grok_radar.errors import ConfigError


def build_adapter(config: Config, *, opener=None, runner=None):
    if config.adapter == "mock":
        return MockAdapter()
    if config.adapter == "xai_api":
        return XaiApiAdapter(model=config.model, opener=opener)
    if config.adapter == "grok_cli":
        return GrokCliAdapter(
            model=config.model,
            binary=config.cli_bin,
            args=config.cli_args,
            passthrough_key=config.passthrough_key,
            offline=config.cli_offline,
            runner=runner,
        )
    raise ConfigError("GROK_RADAR_ADAPTER must be mock, grok_cli, or xai_api")
