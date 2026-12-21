#!/usr/bin/env python3
"""Học và đồng bộ origin công khai của fleet từ request thật.

Không có ``public_url`` trong cấu hình. Khi một request đi qua Cloudflare
Tunnel vào dashboard, Host header chính là tên miền công khai đang phục vụ.
Module này:

- nhận diện request hợp lệ (đến từ loopback, Host là tên miền),
- lưu danh sách origin đã học vào state file ngoài config,
- gộp origin do node khác quảng bá qua gossip,
- suy ra seed WebSocket ``wss://<host>/agent`` cho các node khác.

Chỉ dùng thư viện chuẩn. Không ghi gì ngoài state file trong /var/lib.
"""

import json
import logging
import os
import re
import tempfile
import time

log = logging.getLogger(__name__)

DEFAULT_STATE_PATH = "/var/lib/ductnd/fleet-origins.json"
# Domain bootstrap: node mới chưa từng nhận request công khai vẫn tìm được
# gateway. Các domain khác tự học từ Host header rồi lan qua gossip.
BOOTSTRAP_ORIGINS = ("https://fleet.diepxuan.io.vn",)

MAX_ENTRIES = 256
ENTRY_TTL = 30 * 24 * 3600

_HOST_RE = re.compile(
    r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+$"
)


def state_path():
    """Đường dẫn state file; env để test/nhiều instance tạm."""
    return os.environ.get("DUCTN_FLEET_STATE_PATH") or DEFAULT_STATE_PATH


def _header(headers, name):
    """Lấy header không phân biệt hoa/thường, chịu được dict thường."""
    if headers is None:
        return ""
    try:
        value = headers.get(name, "")
        if value:
            return str(value).strip()
    except Exception:
        pass
    if isinstance(headers, dict):
        lower = name.lower()
        for k, v in headers.items():
            if str(k).lower() == lower:
                return str(v).strip()
    # websockets.Headers có get() không phân biệt hoa/thường; thử vài biến thể
    for alt in (name.lower(), name.title(), name.upper()):
        try:
            value = headers.get(alt, "")
            if value:
                return str(value).strip()
        except Exception:
            continue
    return ""


def _is_loopback(remote):
    remote = str(remote or "").strip()
    if remote.startswith("::ffff:127."):
        return True
    return remote in ("127.0.0.1", "::1", "localhost") or remote.startswith("127.")


def normalize_host(host):
    """Chuẩn hoá Host header thành hostname; trả "" nếu không hợp lệ."""
    host = str(host or "").strip().lower()
    if not host:
        return ""
    if host.startswith("["):  # IPv6 literal
        return ""
    host = host.split("/", 1)[0]
    if host.count(":") == 1:
        host = host.split(":", 1)[0]
    if len(host) > 253 or "." not in host:
        return ""
    if host in ("localhost", "localhost.localdomain"):
        return ""
    # loại IP literal
    parts = host.split(".")
    if all(p.isdigit() for p in parts):
        return ""
    if not _HOST_RE.match(host):
        return ""
    return host


def origin_from_request(headers, remote=""):
    """Suy ra URL https://<host> từ request đi qua tunnel.

    Chỉ tin request đến từ loopback (cloudflared nối vào 127.0.0.1/::1) và
    Host là tên miền công khai. Request trực tiếp từ LAN tới 0.0.0.0 không
    được ghi, tránh máy LAN đầu độc danh sách origin.
    """
    if not _is_loopback(remote):
        return ""
    host = normalize_host(_header(headers, "Host"))
    if not host:
        return ""
    scheme = _header(headers, "X-Forwarded-Proto").lower()
    if scheme not in ("http", "https"):
        scheme = "https"
    return "%s://%s" % (scheme, host)


def normalize_origin(url):
    """Chuẩn hoá URL origin (bỏ path/query, thêm scheme https nếu thiếu)."""
    url = str(url or "").strip()
    if not url:
        return ""
    if url.startswith("wss://"):
        url = "https://" + url[len("wss://"):]
    elif url.startswith("ws://"):
        url = "http://" + url[len("ws://"):]
    if "://" not in url:
        url = "https://" + url
    scheme, rest = url.split("://", 1)
    scheme = scheme.lower()
    if scheme not in ("http", "https"):
        return ""
    host = normalize_host(rest.split("/", 1)[0])
    if not host:
        return ""
    return "%s://%s" % (scheme, host)


def agent_url(origin):
    """Đổi origin https://host thành URL gossip wss://host/agent."""
    origin = normalize_origin(origin)
    if not origin:
        return ""
    if origin.startswith("https://"):
        return "wss://" + origin[len("https://"):] + "/agent"
    return "ws://" + origin[len("http://"):] + "/agent"


def url_host(origin):
    """Trả hostname của origin (để so khớp Host header)."""
    origin = normalize_origin(origin)
    if not origin:
        return ""
    return origin.split("://", 1)[1]


def _safe_file_write(path, text):
    """Ghi atomic, mode 600. Lỗi quyền thì bỏ qua (state chỉ là cache)."""
    directory = os.path.dirname(path) or "."
    try:
        os.makedirs(directory, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".fleet-origins-", dir=directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
            os.chmod(tmp, 0o600)
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
    except OSError as e:
        log.debug("fleet origins: không ghi được %s: %s", path, e)


class OriginStore:
    """Danh sách origin đã học, lưu bền ngoài config.

    Mỗi entry: ``{"url": "https://host", "node_id": "...", "ts": 123.0}``.
    Nhiều node có thể cùng phục vụ một origin (cloudflared failover), nên
    khoá là cặp (url, node_id).
    """

    def __init__(self, path=None):
        self.path = path or state_path()
        self.entries = []  # list[dict]
        self._loaded = False
        self._last_save = 0.0
        self.load()

    def load(self):
        self._loaded = True
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        items = data.get("origins")
        if not isinstance(items, list):
            return
        self.entries = self._clean(items)

    def _clean(self, items):
        now = time.time()
        out = []
        seen = set()
        for item in items:
            if not isinstance(item, dict):
                continue
            url = normalize_origin(item.get("url"))
            node_id = str(item.get("node_id") or "").strip()
            try:
                ts = float(item.get("ts") or 0)
            except (TypeError, ValueError):
                ts = 0.0
            if not url or not node_id:
                continue
            if ts and now - ts > ENTRY_TTL:
                continue
            key = (url, node_id)
            if key in seen:
                continue
            seen.add(key)
            out.append({"url": url, "node_id": node_id, "ts": ts})
        out.sort(key=lambda e: e["ts"], reverse=True)
        return out[:MAX_ENTRIES]

    def _save(self, force=False):
        now = time.time()
        if not force and now - self._last_save < 20:
            return
        payload = {"version": 1, "origins": self.entries}
        _safe_file_write(self.path, json.dumps(payload, ensure_ascii=False, indent=1))
        self._last_save = now

    def record(self, url, node_id, now=None):
        """Ghi nhận một origin do node hiện tại học được từ request thật."""
        url = normalize_origin(url)
        node_id = str(node_id or "").strip()
        if not url or not node_id:
            return False
        ts = time.time() if now is None else float(now)
        for entry in self.entries:
            if entry["url"] == url and entry["node_id"] == node_id:
                if ts <= entry["ts"]:
                    return False
                entry["ts"] = ts
                self._save()
                return True
        self.entries.append({"url": url, "node_id": node_id, "ts": ts})
        self.entries = self._clean(self.entries)
        log.info("fleet: học origin %s (%s)", url, node_id[:12])
        self._save(force=True)
        return True

    def merge(self, items):
        """Gộp entry do node khác gửi qua gossip. Trả True nếu có thay đổi."""
        changed = False
        for item in items or []:
            if not isinstance(item, dict):
                continue
            url = normalize_origin(item.get("url"))
            node_id = str(item.get("node_id") or "").strip()
            if not url or not node_id:
                continue
            try:
                ts = float(item.get("ts") or 0)
            except (TypeError, ValueError):
                continue
            if ts <= 0 or time.time() - ts > ENTRY_TTL:
                continue
            found = False
            for entry in self.entries:
                if entry["url"] == url and entry["node_id"] == node_id:
                    found = True
                    if ts > entry["ts"]:
                        entry["ts"] = ts
                        changed = True
                    break
            if not found:
                self.entries.append({"url": url, "node_id": node_id, "ts": ts})
                changed = True
        if changed:
            self.entries = self._clean(self.entries)
            self._save(force=True)
        return changed

    def payload(self):
        """Dữ liệu gửi qua gossip (bỏ URL trùng, giữ node sở hữu + ts)."""
        return [
            {"url": e["url"], "node_id": e["node_id"], "ts": e["ts"]}
            for e in self.entries[:MAX_ENTRIES]
        ]

    def urls(self):
        """Các origin đã học (mới nhất trước), thêm bootstrap nếu chưa có."""
        learned = {}
        for entry in self.entries:
            ts = entry["ts"]
            if entry["url"] not in learned or ts > learned[entry["url"]]:
                learned[entry["url"]] = ts
        ordered = [
            url for url, _ts in sorted(learned.items(), key=lambda kv: kv[1], reverse=True)
        ]
        for url in BOOTSTRAP_ORIGINS:
            if url not in ordered:
                ordered.append(url)
        return ordered

    def owners_of(self, origin):
        """Tập node_id đã quảng bá origin này."""
        origin = normalize_origin(origin)
        return {e["node_id"] for e in self.entries if e["url"] == origin}

    def urls_for_dial(self, self_node_id):
        """Origin cần dial: bootstrap + origin của node khác.

        Origin chỉ do chính node này phục vụ thì bỏ qua (tránh tự dial).
        Nếu có node khác cũng quảng bá cùng URL (failover nhiều connector)
        thì vẫn dial để tới connector kia.
        """
        owners = {}
        for entry in self.entries:
            owners.setdefault(entry["url"], set()).add(entry["node_id"])
        out = []
        for url in self.urls():
            owned = owners.get(url, set())
            if owned and owned == {self_node_id}:
                continue
            if url not in out:
                out.append(url)
        return out
