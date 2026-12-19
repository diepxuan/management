#!/usr/bin/env python3
"""Xác thực cho fleet dashboard: TOTP + session cookie.

Chỉ dùng thư viện chuẩn (hmac/hashlib/base64/struct/urllib) để chạy được trên
mọi bản Python mà package hỗ trợ. Không lưu state: mọi thứ kiểm được từ
``totp_secret`` trong /etc/ductnd/fleet.conf, nên nhiều replica cùng cấu hình
đều xác thực được cookie/OTP của nhau.

- TOTP: RFC 6238, HMAC-SHA1, 30 giây, 6 chữ số (Google Authenticator).
- Session: ``v1.<exp>.<hmac>`` ký bằng khoá suy ra từ totp_secret.
"""

import base64
import hashlib
import hmac
import os
import struct
import time
from urllib.parse import quote

TOTP_PERIOD = 30
TOTP_DIGITS = 6
TOTP_WINDOW = 1
SESSION_COOKIE = "fleet_session"
SESSION_TTL = 12 * 3600
ISSUER = "ductn fleet"


def generate_secret(length=20):
    """Sinh secret base32 (không padding) cho Google Authenticator."""
    return base64.b32encode(os.urandom(length)).decode("ascii").rstrip("=")


def _decode_secret(secret):
    raw = str(secret or "").strip().replace(" ", "").upper()
    if not raw:
        raise ValueError("totp_secret rỗng")
    pad = "=" * ((8 - len(raw) % 8) % 8)
    return base64.b32decode(raw + pad, casefold=True)


def totp_code(secret, for_time=None, period=TOTP_PERIOD, digits=TOTP_DIGITS):
    """TOTP theo thời gian. Ném ValueError nếu secret không phải base32."""
    key = _decode_secret(secret)
    stamp = time.time() if for_time is None else for_time
    counter = int(stamp // period)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(value % (10 ** digits)).zfill(digits)


def verify_totp(secret, code, for_time=None, window=TOTP_WINDOW):
    """Kiểm mã 6 số, chấp nhận ±window chu kỳ để bù lệch đồng hồ."""
    clean = "".join(ch for ch in str(code or "") if ch.isdigit())
    if len(clean) != TOTP_DIGITS:
        return False
    if for_time is None:
        for_time = time.time()
    try:
        variants = [totp_code(secret, for_time + i * TOTP_PERIOD) for i in range(-window, window + 1)]
    except (ValueError, TypeError):
        return False
    return any(hmac.compare_digest(v, clean) for v in variants)


def _session_key(secret):
    return hmac.new(_decode_secret(secret), b"fleet-session-v1", hashlib.sha256).digest()


def make_session(secret, ttl=SESSION_TTL, now=None):
    """Tạo cookie session stateless: ``v1.<exp>.<hmac>``."""
    base = time.time() if now is None else now
    exp = int(base + ttl)
    sig = hmac.new(_session_key(secret), ("v1.%d" % exp).encode("ascii"), hashlib.sha256).hexdigest()
    return "v1.%d.%s" % (exp, sig)


def verify_session(secret, token, now=None):
    """Kiểm cookie session. False nếu sai định dạng/chữ ký/hết hạn."""
    if not token or not secret:
        return False
    try:
        version, exp, sig = str(token).split(".", 2)
        if version != "v1":
            return False
        exp_int = int(exp)
    except (ValueError, AttributeError):
        return False
    if exp_int <= (time.time() if now is None else now):
        return False
    expected = hmac.new(
        _session_key(secret), ("v1.%d" % exp_int).encode("ascii"), hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected, sig)


def parse_cookies(header):
    """Đọc header Cookie thành dict, chịu được khoảng trắng và giá trị rỗng."""
    out = {}
    for part in str(header or "").split(";"):
        if "=" not in part:
            continue
        name, value = part.split("=", 1)
        name = name.strip()
        if name:
            out[name] = value.strip()
    return out


def cookie_valid(cfg, headers, now=None):
    """Có session hợp lệ trong Cookie header không."""
    secret = (cfg.get("totp_secret") or "").strip()
    if not secret:
        return False
    header = headers.get("Cookie", "") if hasattr(headers, "get") else ""
    token = parse_cookies(header).get(SESSION_COOKIE)
    return verify_session(secret, token, now=now)


def otpauth_uri(secret, issuer=ISSUER, account=None, digits=TOTP_DIGITS, period=TOTP_PERIOD):
    """URI otpauth://totp/... để Google Authenticator quét mã QR."""
    account = account or (issuer.replace(" ", "-"))
    label = "%s:%s" % (quote(issuer, safe=""), quote(account, safe=""))
    return (
        "otpauth://totp/%s?secret=%s&issuer=%s&algorithm=SHA1&digits=%d&period=%d"
        % (label, quote(str(secret).strip().upper(), safe=""), quote(issuer, safe=""), digits, period)
    )


def agent_token(cfg):
    """Token dùng cho /agent.

    Thứ tự: ``agent_token`` đặt tay -> ``token`` xem -> khoá suy từ
    ``totp_secret`` (chung giữa các máy cùng cấu hình). Chỉ cần mọi máy có
    cùng ``totp_secret`` là gossip tự xác thực được, không phải chép tay
    ``agent_token`` và ``token``.
    """
    explicit = (cfg.get("agent_token") or "").strip()
    if explicit:
        return explicit
    view = (cfg.get("token") or "").strip()
    if view:
        return view
    secret = (cfg.get("totp_secret") or "").strip()
    if secret:
        return peer_token(secret)
    return ""


def peer_token(secret):
    """Token gossip suy từ totp_secret, ổn định giữa các máy."""
    key = _decode_secret(secret)
    return hmac.new(key, b"fleet-agent-v1", hashlib.sha256).hexdigest()


def agent_tokens(cfg):
    """Mọi token được chấp nhận cho /agent.

    Giữ kỷ luật tách token: nếu đặt ``agent_token`` riêng thì ``token`` xem
    KHÔNG được dùng cho `/agent`. Không đặt ``agent_token`` thì dùng chung
    ``token`` như trước. Ngoài ra luôn chấp nhận token suy từ ``totp_secret``
    dùng chung — để các máy chỉ cần cùng totp_secret là tự nối được.
    """
    valid = []
    explicit = (cfg.get("agent_token") or "").strip()
    if explicit:
        valid.append(explicit)
    else:
        view = (cfg.get("token") or "").strip()
        if view:
            valid.append(view)
    secret = (cfg.get("totp_secret") or "").strip()
    if secret:
        try:
            derived = peer_token(secret)
        except (ValueError, TypeError):
            derived = ""
        if derived and derived not in valid:
            valid.append(derived)
    return valid
