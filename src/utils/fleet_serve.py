#!/usr/bin/env python3
"""Lệnh CLI cho fleet dashboard.

``ductn fleet:serve``    chạy web server (blocking) để xem trạng thái fleet
``ductn fleet:snapshot`` in snapshot JSON của host hiện tại (để debug)
``ductn fleet:url``      in URL dashboard công khai (tự học + bootstrap)
``ductn fleet:qr``       in URI otpauth + QR cho Google Authenticator

Không còn /etc/ductnd/fleet.conf: secret TOTP, bind, discovery đều cố định
trong code; origin công khai tự học từ Host header và lan qua gossip.
"""

import json
import logging
from urllib.parse import quote

from .registry import register_command
from . import fleet_auth
from . import fleet_origins
from . import fleet_snapshot


@register_command
def d_fleet_serve(args=None):
    """Chạy web dashboard của fleet.

    Usage: ductn fleet:serve [--port PORT]

    Bind cố định 0.0.0.0:8787 (discovery luôn bật); chỉ đổi port để test.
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


def build_url(origins=None):
    """Dựng URL dashboard từ origin đã học; chưa có thì dùng localhost."""
    if origins is None:
        origins = fleet_origins.OriginStore().urls()
    urls = list(origins)
    if urls:
        return urls[0]
    return "http://127.0.0.1:8787"


@register_command
def d_fleet_url(args=None):
    """In URL dashboard công khai.

    Usage: ductn fleet:url [--all]

    Origin học từ Host header của request đi qua Cloudflare Tunnel; bootstrap
    fleet.diepxuan.io.vn luôn có. ``--all`` in mọi origin đã biết, mỗi dòng
    một URL. Chỉ in URL ra stdout nên pipe được:

        xdg-open "$(ductn fleet:url)"
    """
    urls = fleet_origins.OriginStore().urls()
    if "--all" in (args or []):
        for url in urls:
            print(url)
        return
    print(build_url(urls))


def otpauth_uri(cfg=None):
    """URI otpauth cho Google Authenticator (secret cố định trong code)."""
    secret = fleet_auth.TOTP_SECRET
    return fleet_auth.otpauth_uri(secret, issuer=fleet_auth.ISSUER, account="fleet")


def render_qr(uri):
    """Vẽ QR ra terminal bằng segno. Không có segno thì trả "" .

    Gọi ở đây và catch mọi lỗi vì QR chỉ là tiện ích — lệnh vẫn phải in
    được URI otpauth để thêm tay vào Google Authenticator.
    """
    try:
        import io

        import segno
    except ImportError:
        return ""
    try:
        buf = io.StringIO()
        segno.make(uri).terminal(out=buf, compact=True, border=2)
        return buf.getvalue()
    except Exception:
        return ""


@register_command
def d_fleet_qr(args=None):
    """In mã QR otpauth để thêm fleet vào Google Authenticator.

    Usage: ductn fleet:qr [--no-qr]

    Secret cố định trong code nên mọi máy đều in ra cùng một QR. Quét một
    lần là dùng được cho mọi dashboard/replica.
    """
    uri = otpauth_uri()
    print(uri)
    if "--no-qr" in (args or []):
        return
    art = render_qr(uri)
    if art:
        print(art)
    else:
        logging.warning("Không vẽ được QR (thiếu segno); thêm URI trên bằng tay.")
