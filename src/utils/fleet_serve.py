#!/usr/bin/env python3
"""Lệnh CLI cho fleet dashboard.

``ductn fleet:serve``    chạy web server (blocking) để xem trạng thái fleet
``ductn fleet:snapshot`` in snapshot JSON của host hiện tại (để debug)
``ductn fleet:url``      in URL dashboard kèm token để mở bằng trình duyệt
"""

import json
import logging
from urllib.parse import quote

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


def build_url(cfg, with_token=True):
    """Dựng URL dashboard từ cấu hình.

    ``public_url`` được ưu tiên: dashboard thường nằm sau tunnel/domain chứ
    không phải địa chỉ bind. Không có thì đoán từ listen + port.
    """
    base = (cfg.get("public_url") or "").strip().rstrip("/")

    if not base:
        host = (cfg.get("listen") or "127.0.0.1").strip()
        # Bind 0.0.0.0 là "nghe mọi mặt", không phải địa chỉ gõ vào trình duyệt
        if host in ("", "0.0.0.0", "::", "[::]"):
            host = "127.0.0.1"
        base = "http://%s:%s" % (host, cfg.get("port") or "8787")

    token = (cfg.get("token") or "").strip()
    if not with_token or not token:
        return base

    sep = "&" if "?" in base else "?"
    return "%s%stoken=%s" % (base, sep, quote(token))


@register_command
def d_fleet_url(args=None):
    """In URL của fleet dashboard, kèm token nếu đã đặt.

    Usage: ductn fleet:url [--no-token]

    Chỉ in đúng URL ra stdout nên dùng được trong pipe:

        xdg-open "$(ductn fleet:url)"
    """
    url = build_url(fleet_snapshot.read_config(), with_token="--no-token" not in (args or []))
    print(url)
