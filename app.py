#!/usr/bin/env python3
"""Entry point for mqtt4mhi.

Run modes:
  python3 app.py                        # env vars only
  python3 app.py --config config.yaml   # config file (env vars still override)
  docker compose up                     # env vars via docker-compose.yml
"""
from __future__ import annotations

import argparse
import logging
import os
import re
import sys
from pathlib import Path


def _setup_logging() -> None:
    level_name = os.environ.get('PYTHONLOGLEVEL', os.environ.get('LOG_LEVEL', 'INFO')).upper()
    level = getattr(logging, level_name, logging.INFO)
    logging.basicConfig(
        level=level,
        format='%(levelname)s:%(name)s:%(message)s',
        stream=sys.stdout,
    )


def _persist_operator_id(config_path: str | None, operator_id: str) -> None:
    """Write the generated operator_id back into config.yaml so it survives restarts."""
    if not config_path:
        logging.getLogger('mqtt4mhi.app').info(
            'operator_id %s generated — set BRIDGE_OPERATOR_ID=%s to persist it across restarts.',
            operator_id, operator_id,
        )
        return
    p = Path(config_path)
    if not p.exists():
        return
    text = p.read_text()
    if re.search(r'^\s*#?\s*operator_id\s*:', text, re.MULTILINE):
        text = re.sub(
            r'(^\s*)#?\s*(operator_id\s*:.*)$',
            rf'\g<1>operator_id: "{operator_id}"',
            text,
            flags=re.MULTILINE,
        )
    else:
        text = re.sub(
            r'(bridge\s*:\s*\n)',
            rf'\1  operator_id: "{operator_id}"  # auto-generated\n',
            text,
        )
    p.write_text(text)
    logging.getLogger('mqtt4mhi.app').info(
        'Persisted generated operator_id %s to %s', operator_id, config_path
    )


def main() -> None:
    _setup_logging()
    parser = argparse.ArgumentParser(description='MHI WF-RAC to MQTT bridge (mqtt4mhi)')
    parser.add_argument(
        '--config',
        default=None,
        help='Path to config.yaml (optional – all settings can be supplied via env vars)',
    )
    args = parser.parse_args()

    # Fall back to well-known paths if --config not given
    config_path: str | None = args.config
    if config_path is None:
        for candidate in ['/config/config.yaml', 'config.yaml']:
            if Path(candidate).exists():
                config_path = candidate
                break

    from mqtt4mhi import __version__
    from mqtt4mhi.config import load_config
    from mqtt4mhi.bridge import MqttBridge

    logging.getLogger('mqtt4mhi').info('mqtt4mhi %s starting', __version__)

    config = load_config(config_path)
    bridge = MqttBridge(config)

    if bridge._operator_id_generated:
        _persist_operator_id(config_path, bridge._operator_id)

    bridge.run_forever()


if __name__ == '__main__':
    main()
