#!/usr/bin/env python3
"""Web server của fleet dashboard: HTTP tĩnh + JSON + WebSocket.

Một cổng duy nhất phục vụ cả ba thứ, nhờ hook ``process_request`` của
``websockets``: request thường trả HTML/JSON, request nâng cấp thì thành
WebSocket.

Ranh giới bảo mật: module này KHÔNG import bất cứ thứ gì từ tầng command
(``registry``, ``system``, ``vm``, ...). Nó chỉ đọc snapshot đã thu thập sẵn.
Không có đường nào từ HTTP tới subprocess.
"""

import asyncio
import json
import logging
import os
import sys
import time

from websockets.asyncio.server import serve
from websockets.datastructures import Headers
from websockets.http11 import Response

from . import fleet_snapshot

log = logging.getLogger(__name__)

PAGE_NAME = "fleet_page.html"


def _page_html():
    """Đọc index.html, chịu được cả chạy từ source lẫn PyInstaller onefile."""
    candidates = []

    # PyInstaller onefile: --add-data "utils/fleet_page.html:utils"
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(os.path.join(meipass, "utils", PAGE_NAME))

    # Chạy từ source: file nằm cạnh module này
    candidates.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), PAGE_NAME))

    for path in candidates:
        try:
            with open(path, "r", encoding="utf-8") as f:
                return f.read()
        except OSError:
            continue

    return (
        "<!DOCTYPE html><meta charset=utf-8><h1>Fleet</h1>"
        "<p>Không tìm thấy %s trong gói cài đặt.</p>" % PAGE_NAME
    )


def _response(status, reason, body, ctype="application/json; charset=utf-8"):
    h = Headers()
    h["Content-Type"] = ctype
    h["Content-Length"] = str(len(body))
    h["Cache-Control"] = "no-store"
    h["X-Content-Type-Options"] = "nosniff"
    return Response(status, reason, h, body)


def _json_response(obj, status=200, reason="OK"):
    body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    return _response(status, reason, body)


class Store:
    """Giữ snapshot của các node và đẩy cho client đang kết nối.

    Giai đoạn 1 chỉ có node của chính máy này. Giai đoạn 2 sẽ thêm các node
    nhận được qua gossip — cấu trúc ``nodes`` đã sẵn sàng cho việc đó.
    """

    def __init__(self, cfg):
        self.cfg = cfg
        self.nodes = {}
        self.clients = set()
        try:
            self.interval = max(1, int(cfg.get("interval", "3")))
        except ValueError:
            self.interval = 3
        self.started = time.time()

    def view(self):
        now = time.time()
        nodes = []
        for snap in self.nodes.values():
            age = round(now - snap.get("ts", 0), 1)
            nodes.append({**snap, "age": age, "stale": age > max(15, self.interval * 3)})

        return {
            "gateway": fleet_snapshot._node_id(),
            "count": len(nodes),
            "peers": self.cfg.get("peers", []),
            "uptime": int(now - self.started),
            "nodes": sorted(nodes, key=lambda n: (n.get("role") != "pve", n.get("hostname", ""))),
        }

    async def refresh(self):
        # collect() gọi subprocess (systemctl, zpool, dpkg-query) nên phải
        # chạy ngoài event loop để không chặn client khác.
        snap = await asyncio.to_thread(fleet_snapshot.collect)
        self.nodes[snap["node_id"]] = snap
        await self.broadcast()

    async def broadcast(self):
        if not self.clients:
            return
        payload = json.dumps(self.view(), ensure_ascii=False)
        dead = []
        for ws in self.clients:
            try:
                await ws.send(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.clients.discard(ws)

    async def run(self):
        while True:
            try:
                await self.refresh()
            except Exception as e:  # không để một lần lỗi giết cả vòng lặp
                log.warning("fleet: thu thập snapshot lỗi: %s", e)
            await asyncio.sleep(self.interval)

    async def serve_client(self, ws):
        self.clients.add(ws)
        try:
            await ws.send(json.dumps(self.view(), ensure_ascii=False))
            async for _ in ws:
                # Client không cần gửi gì; đọc để phát hiện đóng kết nối.
                pass
        except Exception:
            pass
        finally:
            self.clients.discard(ws)


def _authorized(cfg, path, headers):
    """Kiểm tra token nếu có cấu hình.

    Không đặt token + bind loopback = chế độ dev, cho phép.
    Có token thì bắt buộc đúng, dù bind ở đâu.
    """
    token = (cfg.get("token") or "").strip()
    if not token:
        return True

    query = path.split("?", 1)[1] if "?" in path else ""
    for pair in query.split("&"):
        if pair.startswith("token="):
            if pair[len("token="):] == token:
                return True

    auth = headers.get("Authorization", "")
    if auth.startswith("Bearer ") and auth[7:].strip() == token:
        return True

    return False


async def _run_server(cfg, page):
    store = Store(cfg)
    log.info(
        "fleet: phục vụ tại http://%s:%s (token=%s)",
        cfg["listen"],
        cfg["port"],
        "có" if (cfg.get("token") or "").strip() else "không",
    )

    async def handler(ws):
        await store.serve_client(ws)

    async def process_request(connection, request):
        path = request.path
        route = path.split("?", 1)[0]

        if not _authorized(cfg, path, request.headers):
            return _json_response({"error": "unauthorized"}, 401, "Unauthorized")

        if route == "/ws":
            # Trả None để websockets tiếp tục bắt tay WebSocket bình thường.
            return None

        if route in ("/", "/index.html"):
            return _response(
                200, "OK", page.encode("utf-8"), "text/html; charset=utf-8"
            )

        if route == "/api/view":
            return _json_response(store.view())

        if route == "/favicon.ico":
            # Trả rỗng để trình duyệt không báo 404 trong console.
            return _response(204, "No Content", b"", "image/x-icon")

        if route == "/api/health":
            return _json_response(
                {"ok": True, "nodes": len(store.nodes), "clients": len(store.clients)}
            )

        return _json_response({"error": "not found"}, 404, "Not Found")

    refresh_task = asyncio.create_task(store.run())
    try:
        async with serve(
            handler,
            cfg["listen"],
            int(cfg["port"]),
            process_request=process_request,
            ping_interval=20,
            ping_timeout=20,
            max_size=64 * 1024,
        ):
            await asyncio.Future()
    finally:
        refresh_task.cancel()


def run(cfg=None):
    """Chạy server ở chế độ blocking (dùng cho thread hoặc CLI)."""
    cfg = cfg or fleet_snapshot.read_config()

    # Không cho bind ra ngoài loopback khi chưa đặt token — tránh vô tình
    # phơi dashboard root ra LAN.
    if not fleet_snapshot._is_loopback(cfg["listen"]) and not (cfg.get("token") or "").strip():
        raise RuntimeError(
            "Từ chối bind %s khi chưa đặt token trong %s"
            % (cfg["listen"], fleet_snapshot.FLEET_CONF_PATH)
        )

    page = _page_html()
    asyncio.run(_run_server(cfg, page))
