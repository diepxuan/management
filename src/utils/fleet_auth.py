#!/usr/bin/env python3
"""Xác thực cho fleet dashboard: TOTP + session cookie.

Chỉ dùng thư viện chuẩn (hmac/hashlib/base64/struct/urllib) để chạy được trên
mọi bản Python mà package hỗ trợ. Không còn file cấu hình: một secret TOTP
chung được nhúng trong code, mọi bản cài đều dùng cùng secret nên cookie
session, mã OTP và token gossip tự khớp nhau giữa các máy.

- TOTP: RFC 6238, HMAC-SHA1, 30 giây, 6 chữ số (Google Authenticator).
- Session: ``v1.<exp>.<hmac>`` ký bằng khoá suy ra từ totp_secret.
- Token gossip: HMAC(secret, "fleet-agent-v1"), không cần cấu hình tay.

Lưu ý bảo mật: secret nằm trong package phát hành công khai, nên đây là lớp
ngăn truy cập tình cờ, không phải bí mật thật. Lớp bảo vệ thật là Cloudflare
Access (hoặc một lớp auth ở edge) đặt trước dashboard.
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

# Secret dùng chung, nhúng trong code — không có fleet.conf, không sinh theo
# máy. Mọi bản ductn dùng chung giá trị này.
TOTP_SECRET = "GTQYEMFMBVHEHBJEGKEYY7GRQJ2ZBGX7"


def generate_secret(length=20):
    """Sinh secret base32 (không padding) — dùng cho test, không dùng vận hành."""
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


def cookie_valid(headers, now=None):
    """Có session hợp lệ trong Cookie header không."""
    header = headers.get("Cookie", "") if hasattr(headers, "get") else ""
    token = parse_cookies(header).get(SESSION_COOKIE)
    return verify_session(TOTP_SECRET, token, now=now)


def otpauth_uri(secret=TOTP_SECRET, issuer=ISSUER, account=None, digits=TOTP_DIGITS, period=TOTP_PERIOD):
    """URI otpauth://totp/... để Google Authenticator quét mã QR."""
    account = account or (issuer.replace(" ", "-"))
    label = "%s:%s" % (quote(issuer, safe=""), quote(account, safe=""))
    return (
        "otpauth://totp/%s?secret=%s&issuer=%s&algorithm=SHA1&digits=%d&period=%d"
        % (label, quote(str(secret).strip().upper(), safe=""), quote(issuer, safe=""), digits, period)
    )


def peer_token(secret=TOTP_SECRET):
    """Token gossip suy từ secret chung, ổn định giữa các máy."""
    key = _decode_secret(secret)
    return hmac.new(key, b"fleet-agent-v1", hashlib.sha256).hexdigest()


def agent_token():
    """Token dùng cho /agent — luôn suy từ secret chung, không cấu hình tay."""
    return peer_token(TOTP_SECRET)
