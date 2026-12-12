#!/usr/bin/env python3
"""Lệnh CLI cho fleet dashboard.

``ductn fleet:serve``    chạy web server (blocking) để xem trạng thái fleet
``ductn fleet:snapshot`` in snapshot JSON của host hiện tại (để debug)
"""

import json
import logging

from .registry import register_command
from . import fleet_snapshot


@register_command
def d_fleet_serve(args=None):
    """Chạy web dashboard của fleet.

    Usage: ductn fleet:serve [--port PORT] [--listen ADDR]

    Mặc định bind 127.0.0.1:8787. Cấu hình bền nằm ở /etc/ductnd/fleet.conf.
    """
    try:
        from . import fleet_web
    except ImportError as e:
        logging.error(
            "Thiếu thư viện websockets>=12 (%s). Cài bằng: pip install 'websockets>=12'",
            e,
        )
        return

    cfg = fleet_snapshot.read_config()
    for i, a in enumerate(args or []):
        if a in ("--port", "-p") and i + 1 < len(args):
            cfg["port"] = args[i + 1]
        elif a in ("--listen", "-l") and i + 1 < len(args):
            cfg["listen"] = args[i + 1]

    try:
        fleet_web.run(cfg)
    except KeyboardInterrupt:
        logging.info("fleet: dừng")
    except RuntimeError as e:
        logging.error("%s", e)
        return
    except OSError as e:
        logging.error("fleet: không mở được cổng %s: %s", cfg.get("port"), e)


@register_command
def d_fleet_snapshot(args=None):
    """In snapshot JSON của host hiện tại.

    Usage: ductn fleet:snapshot [--pretty]
    """
    snap = fleet_snapshot.collect()
    pretty = "--pretty" in (args or [])
    print(json.dumps(snap, ensure_ascii=False, indent=1 if pretty else None))
