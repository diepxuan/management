#!/usr/bin/env python3
"""Lệnh CLI cho fleet dashboard.

``ductn fleet:serve``    chạy web server (blocking) để xem trạng thái fleet
``ductn fleet:snapshot`` in snapshot JSON của host hiện tại (để debug)
``ductn fleet:url``      in URL dashboard kèm token để mở bằng trình duyệt
"""

import json
import logging
import os
import time
from urllib.parse import quote

from .registry import register_command
from . import fleet_auth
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


def otpauth_uri(cfg):
    """URI otpauth cho Google Authenticator, hoặc "" nếu chưa có totp_secret."""
    secret = (cfg.get("totp_secret") or "").strip()
    if not secret:
        return ""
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

    Cần ``totp_secret`` trong /etc/ductnd/fleet.conf (sinh bằng
    ``ductn fleet:totp:init``). In URI otpauth và QR ra terminal; quét mã
    bằng Google Authenticator để sinh mã 6 số cho trang đăng nhập dashboard.
    """
    cfg = fleet_snapshot.read_config()
    uri = otpauth_uri(cfg)
    if not uri:
        logging.error(
            "Chưa có totp_secret trong /etc/ductnd/fleet.conf. "
            "Chạy: ductn fleet:totp:init"
        )
        return
    print(uri)
    if "--no-qr" in (args or []):
        return
    art = render_qr(uri)
    if art:
        print(art)
    else:
        logging.warning("Không vẽ được QR (thiếu segno); thêm URI trên bằng tay.")


@register_command
def d_fleet_totp_init(args=None):
    """Sinh totp_secret cho fleet dashboard và in hướng dẫn.

    Usage: ductn fleet:totp:init [--force]

    Ghi ``totp_secret`` vào /etc/ductnd/fleet.conf (giữ nguyên các khoá khác).
    Không ghi đè nếu đã có, trừ khi truyền ``--force``. In luôn QR để thêm
    vào Google Authenticator.
    """
    import configparser

    path = os.environ.get("DUCTN_FLEET_CONF") or fleet_snapshot.FLEET_CONF_PATH
    cp = configparser.ConfigParser()
    cp.read(path)
    if not cp.has_section("fleet"):
        cp.add_section("fleet")
    existing = (cp["fleet"].get("totp_secret") or "").strip()
    if existing and "--force" not in (args or []):
        logging.info("totp_secret đã có trong %s (dùng --force để đổi)", path)
        print(otpauth_uri({"totp_secret": existing}))
        return

    secret = fleet_auth.generate_secret()
    cp["fleet"]["totp_secret"] = secret
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            cp.write(f)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    except OSError as e:
        logging.error("Không ghi được %s: %s", path, e)
        return

    uri = fleet_auth.otpauth_uri(secret, issuer=fleet_auth.ISSUER, account="fleet")
    print("Đã ghi totp_secret vào %s" % path)
    print(uri)
    art = render_qr(uri)
    if art:
        print(art)
