#!/usr/bin/env python3
"""Web server + gossip của fleet dashboard.

Một cổng phục vụ ba thứ: trang HTML, JSON, và WebSocket — cho cả browser
(``/ws``) lẫn agent khác (``/agent``).

Ranh giới bảo mật: module này KHÔNG import bất cứ thứ gì từ tầng command
(``registry``, ``system``, ``vm``, ...). Nó chỉ đọc snapshot đã thu thập sẵn.
Không có đường nào từ HTTP tới subprocess.

Gossip: mỗi agent giữ kết nối outbound tới các seed trong ``peers``, tới
peer tìm thấy qua discovery LAN, và tới gateway công khai (``gateway_url``).
Khi nhận snapshot mới hơn, nó lưu rồi forward cho các kết nối khác (hop ≤
giới hạn). Nhờ vậy một agent bất kỳ có view đủ của cả fleet, kể cả khi các
máy nằm ở nhiều mạng khác nhau — chỉ cần mỗi máy gọi ra được ít nhất một
seed.

Chỉ dùng kết nối OUTBOUND. Máy sau NAT (LAN) vẫn tham gia được mà không cần
mở cổng: nó gọi ra VPS/gateway, và phía kia trả lời ngược lại trên chính
kết nối đó.

Xác thực browser: có token trong URL/Bearer thì vào thẳng; không có thì phải
nhập mã TOTP 6 số (Google Authenticator) để đổi lấy cookie session. Cookie
và TOTP đều kiểm được stateless từ ``totp_secret`` nên mọi replica cùng cấu
hình đều xác thực được nhau.
"""

import asyncio
import hashlib
import hmac
import json
import logging
import os
import ssl as _ssl
import sys
import time
from urllib.parse import parse_qs, quote

from websockets.asyncio.client import connect
from websockets.asyncio.server import serve
from websockets.datastructures import Headers
from websockets.http11 import Response

from . import fleet_auth
from . import fleet_discovery
from . import fleet_snapshot

log = logging.getLogger(__name__)

PAGE_NAME = "fleet_page.html"
PROTOCOL = 1

# Một cluster 400 khách cho ra view ~185 KB. Để 64 KB như bản đầu sẽ
# khiến kết nối bị cắt giữa chừng khi cluster lớn dần.
MAX_MESSAGE = 2 * 1024 * 1024

# Gateway mất bao lâu thì thử lại. Peer LAN đổi IP thì beacon mới sẽ tự đưa
# địa chỉ mới; peer chết vẫn được dial lại theo backoff của chính nó.
GATEWAY_BACKOFF = 5.0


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


def _response(status, reason, body, ctype="application/json; charset=utf-8", extra=None):
    h = Headers()
    h["Content-Type"] = ctype
    h["Content-Length"] = str(len(body))
    h["Cache-Control"] = "no-store"
    h["X-Content-Type-Options"] = "nosniff"
    for key, value in (extra or {}).items():
        h[key] = value
    return Response(status, reason, h, body)


def _json_response(obj, status=200, reason="OK"):
    body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    return _response(status, reason, body)


def _truthy(value, default=True):
    if value is None:
        return default
    return str(value).strip().lower() not in ("0", "false", "no", "off", "")


LOGIN_PAGE = """<!DOCTYPE html>
<html lang="vi"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ductn fleet — đăng nhập</title>
<style>
body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;
background:#0f1115;color:#d7dce5;font:14px/1.5 ui-monospace,Menlo,Consolas,monospace}
.box{background:#171a21;border:1px solid #262b36;border-radius:10px;padding:26px 28px;width:320px}
h1{font-size:15px;margin:0 0 6px}
p{color:#7c8798;font-size:12px;margin:0 0 16px}
input{font:inherit;width:100%;box-sizing:border-box;padding:9px 10px;border-radius:6px;
border:1px solid #262b36;background:#0b0d11;color:#d7dce5;letter-spacing:.2em;text-align:center}
button{font:inherit;width:100%;margin-top:12px;padding:9px 10px;border-radius:6px;
border:1px solid #262b36;background:#1e2430;color:#d7dce5;cursor:pointer}
button:hover{background:#27303f}
.err{color:#f87171;font-size:12px;min-height:18px;margin-top:8px}
a{color:#60a5fa}
</style></head><body>
<form class="box" method="GET" action="/login" autocomplete="off">
<h1>ductn fleet</h1>
<p>Nhập mã 6 số trong Google Authenticator.</p>
<input name="code" inputmode="numeric" autocomplete="one-time-code" maxlength="8" autofocus required>
<button type="submit">Đăng nhập</button>
<div class="err">__ERR__</div>
</form>
<script>
(function () {
  var f = document.querySelector('form')
  f.addEventListener('submit', function (ev) {
    ev.preventDefault()
    var code = (f.code.value || '').replace(/\s+/g, '')
    if (!/^[0-9]{6,8}$/.test(code)) {
      f.querySelector('.err').textContent = 'Mã phải gồm 6 chữ số'
      return
    }
    fetch('/login?code=' + encodeURIComponent(code), { credentials: 'same-origin' })
      .then(function (r) {
        if (r.ok || r.redirected) { location.href = '/'; return }
        f.querySelector('.err').textContent = 'Mã không đúng, thử lại'
      })
      .catch(function () { f.querySelector('.err').textContent = 'Không kết nối được' })
  })
})()
</script>
</body></html>
"""


class Store:
    """Giữ snapshot của cả fleet và các kết nối đang mở."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.nodes = {}
        self.clients = set()          # WebSocket của browser
        self.peers = {}               # node_id -> WebSocket (agent khác)
        self.direction = {}           # node_id -> "inbound" | "outbound"
        self.known_seeds = set()      # seed tĩnh + gateway + peer discovery
        self.seed_tasks = {}          # seed -> asyncio.Task đang dial
        self.discovery = None
        self.self_id = fleet_snapshot._node_id()
        try:
            self.interval = max(1, int(cfg.get("interval", "3")))
        except (TypeError, ValueError):
            self.interval = 3
        try:
            self.hop_limit = max(1, int(cfg.get("hop_limit", "3")))
        except (TypeError, ValueError):
            self.hop_limit = 3
        self.started = time.time()

    # ---------------- dữ liệu ----------------

    def merge(self, snap):
        """Lưu snapshot nếu mới hơn. Trả True nếu đây là bản mới.

        Không chỉ so ``seq``: khi một node restart, ``seq`` quay về 1. Nếu so
        thuần ``seq`` thì bản mới bị coi là cũ và node đó "đóng băng" ở dữ
        liệu cũ. Vì vậy chỉ từ chối khi cả ``seq`` không lớn hơn VÀ ``ts``
        không mới hơn đáng kể.
        """
        if not isinstance(snap, dict):
            return False
        nid = snap.get("node_id")
        if not nid:
            return False

        old = self.nodes.get(nid)
        if old:
            newer_seq = snap.get("seq", 0) > old.get("seq", 0)
            newer_ts = snap.get("ts", 0) > old.get("ts", 0) + 5
            if not newer_seq and not newer_ts:
                return False

        self.nodes[nid] = snap
        return True

    def view(self):
        now = time.time()
        limit = max(15, self.interval * 3)
        nodes = []
        seen = {}

        for snap in self.nodes.values():
            age = round(now - snap.get("ts", 0), 1)
            stale = age > limit

            host = dict(snap)
            # Mỗi node PVE báo cá C cluster, nên giữ guests trong từng node sẽ
            # nhân bản dữ liệu theo số node. Gom một lần ở đây, và chỉ giữ
            # node nào có dữ liệu tươi nhất cho mỗi vmid.
            guests = host.pop("guests", None) or []
            host["guest_count"] = len(guests)

            pve = host.get("pve")
            if isinstance(pve, dict) and "guests" in pve:
                pve = {k: v for k, v in pve.items() if k != "guests"}
                host["pve"] = pve

            nodes.append({**host, "age": age, "stale": stale})

            for g in guests:
                if not isinstance(g, dict):
                    continue
                vmid = g.get("vmid")
                if not vmid:
                    continue
                old = seen.get(vmid)
                if old is None or snap.get("ts", 0) > old[1]:
                    seen[vmid] = (g, snap.get("ts", 0), age, stale)

        guests_out = []
        for vmid, (g, _ts, age, stale) in seen.items():
            guests_out.append({**g, "age": age, "stale": stale})
        guests_out.sort(key=lambda g: (g.get("node", ""), g.get("vmid", 0)))

        return {
            "gateway": self.self_id,
            "count": len(nodes),
            "peers": sorted(self.peers.keys()),
            "peers_configured": self.cfg.get("peers", []),
            "seeds": sorted(self.known_seeds),
            "uptime": int(now - self.started),
            "protocol": PROTOCOL,
            "nodes": sorted(nodes, key=lambda n: (n.get("role") != "pve", n.get("hostname", ""))),
            "guests": guests_out,
        }

    # ---------------- vòng đời ----------------

    async def refresh(self):
        # collect() gọi subprocess (systemctl, zpool, dpkg-query) nên phải
        # chạy ngoài event loop để không chặn client khác.
        snap = await asyncio.to_thread(fleet_snapshot.collect)
        if snap.get("node_id") != self.self_id:
            log.warning(
                "fleet: snapshot mang node_id %r nhưng agent là %r — bản thân máy "
                "này sẽ không được chia sẻ",
                snap.get("node_id"),
                self.self_id,
            )
        self.merge(snap)
        await self.broadcast()

    async def broadcast(self):
        """Đẩy view cho browser và snapshot của mình cho peer."""
        if self.clients:
            payload = json.dumps(self.view(), ensure_ascii=False)
            dead = []
            for ws in self.clients:
                try:
                    await ws.send(payload)
                except Exception:
                    dead.append(ws)
            for ws in dead:
                self.clients.discard(ws)

        own = self.nodes.get(self.self_id)
        if own and self.peers:
            await self._send_peers({"type": "snap", "hop": 0, "data": own})

    async def _send_peers(self, msg, exclude=None):
        payload = json.dumps(msg, ensure_ascii=False)
        dead = []
        for nid, ws in list(self.peers.items()):
            if ws is exclude:
                continue
            try:
                await ws.send(payload)
            except Exception:
                dead.append(nid)
        for nid in dead:
            self._drop_peer(nid)

    async def run(self):
        while True:
            try:
                await self.refresh()
            except Exception as e:  # không để một lần lỗi giết cả vòng lặp
                log.warning("fleet: thu thập snapshot lỗi: %s", e)
            await asyncio.sleep(self.interval)

    # ---------------- phía agent (gossip) ----------------

    def _preferred_direction(self, peer_id):
        """Hai bên cùng tính ra một hướng, nên chọn được đúng một kết nối.

        Nếu cả hai cùng dial nhau sẽ có 2 kết nối. Quy ước: bên có node_id
        nhỏ hơn là bên dial. Hai bên tính độc lập nhưng ra cùng kết quả, nên
        không cần thoả thuận thêm.
        """
        return "outbound" if self.self_id < peer_id else "inbound"

    def _drop_peer(self, node_id):
        self.peers.pop(node_id, None)
        self.direction.pop(node_id, None)

    def register_peer(self, peer_id, ws, direction):
        """Đăng ký kết nối tới peer, loại bỏ kết nối trùng hướng.

        Trả về False nếu kết nối này không được giữ (phải đóng).
        """
        if not peer_id:
            return False
        if peer_id == self.self_id:
            # Thường gặp khi clone VM/CT: hai máy dùng chung /etc/machine-id.
            # Không cảnh báo thì triệu chứng chỉ là "không thấy node kia",
            # rất khó đoán nguyên nhân.
            log.warning(
                "fleet: peer %s trùng node_id với chính máy này — có thể hai máy "
                "dùng chung /etc/machine-id. Đặt DUCTN_NODE_ID khác nhau.",
                str(peer_id)[:12],
            )
            return False

        if self.peers.get(peer_id) is not None:
            keep = self._preferred_direction(peer_id)
            current = self.direction.get(peer_id)
            if current == keep or direction != keep:
                return False
            self._drop_peer(peer_id)

        self.peers[peer_id] = ws
        self.direction[peer_id] = direction
        log.info("fleet: peer %s (%s), tổng %d", str(peer_id)[:12], direction, len(self.peers))
        return True

    async def handle_agent_message(self, raw, ws):
        try:
            m = json.loads(raw)
        except (TypeError, ValueError):
            return

        if not isinstance(m, dict) or m.get("type") != "snap":
            return

        try:
            hop = int(m.get("hop", 0) or 0)
        except (TypeError, ValueError):
            hop = 0
        if hop > self.hop_limit:
            return

        snap = m.get("data") or {}
        if self.merge(snap) and hop < self.hop_limit:
            # Forward cho các kết nối khác, trừ nơi vừa gửi tới.
            await self._send_peers({"type": "snap", "hop": hop + 1, "data": snap}, exclude=ws)

    def _peer_url(self, seed):
        if seed.startswith("ws://") or seed.startswith("wss://"):
            return seed
        return "ws://%s/agent" % seed

    def _peer_ssl(self, url):
        if not url.startswith("wss://"):
            return None
        if not _truthy(self.cfg.get("tls_verify"), True):
            ctx = _ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = _ssl.CERT_NONE
            return ctx
        return _ssl.create_default_context()

    def _auth_headers(self):
        # Token gossip riêng; không đặt thì dùng chung token xem (hành vi cũ),
        # cuối cùng mới rơi về khoá TOTP chung — nhờ đó các máy chỉ cần cấu
        # hình cùng totp_secret là tự nối được, không phải chép agent_token.
        token = fleet_auth.agent_token(self.cfg)
        return {"Authorization": "Bearer %s" % token} if token else {}

    async def dial(self, seed, backoff=2.0):
        """Giữ kết nối tới một seed, tự nối lại khi rớt."""
        url = self._peer_url(seed)
        headers = self._auth_headers()
        ssl_ctx = self._peer_ssl(url)

        while True:
            peer_id = None
            ws = None
            try:
                async with connect(
                    url,
                    additional_headers=headers,
                    ssl=ssl_ctx,
                    ping_interval=20,
                    ping_timeout=20,
                    open_timeout=10,
                    max_size=MAX_MESSAGE,
                ) as ws:
                    await ws.send(
                        json.dumps({"type": "hello", "node_id": self.self_id, "protocol": PROTOCOL})
                    )

                    # Chờ hello của phía bên kia để biết node_id trước khi
                    # đăng ký. Bỏ qua các frame khác (view của browser).
                    peer_id = await self._await_hello(ws)
                    if peer_id is None:
                        raise ConnectionError("không nhận được hello")
                    if peer_id == self.self_id:
                        # Seed trỏ về chính máy (gateway/public_url của hub).
                        # Kết nối vui lòng không có ích; bỏ hẳn, đừng retry.
                        log.info("fleet: seed %s là chính máy này, bỏ qua", seed)
                        return

                    if not self.register_peer(peer_id, ws, "outbound"):
                        raise ConnectionError("đã có kết nối tốt hơn")

                    backoff = 2.0
                    log.info("fleet: nối được seed %s (%s)", seed, str(peer_id)[:12])

                    async for raw in ws:
                        await self.handle_agent_message(raw, ws)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.debug("fleet: seed %s lỗi: %s", seed, e)
            finally:
                if ws is not None and peer_id and self.peers.get(peer_id) is ws:
                    self._drop_peer(peer_id)

            await asyncio.sleep(backoff)
            backoff = min(backoff * 1.8, 30.0)

    async def _await_hello(self, ws, timeout=10.0):
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            raw = await asyncio.wait_for(ws.recv(), timeout=remaining)
            try:
                m = json.loads(raw)
            except (TypeError, ValueError):
                continue
            if not isinstance(m, dict):
                continue
            if m.get("type") == "hello":
                return m.get("node_id")
            if m.get("type") == "snap":
                await self.handle_agent_message(raw, ws)

    def _seeds(self):
        """Seed tĩnh + peer discovery + gateway, khử trùng.

        Bỏ seed trùng với chính node mình (beacon của chính mình đã bị lọc
        theo node_id, nhưng seed tay có thể trỏ nhầm về máy này).
        """
        seeds = list(self.cfg.get("peers") or [])
        seeds += sorted(self.known_seeds)
        out = []
        for s in seeds:
            s = (s or "").strip()
            if s and s not in out:
                out.append(s)
        return out

    def _ensure_seed(self, seed):
        """Bắt đầu dial một seed nếu chưa có task đang chạy cho nó."""
        seed = (seed or "").strip()
        if not seed:
            return
        if seed in self.seed_tasks and not self.seed_tasks[seed].done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            # Gọi ngoài event loop (test/khởi tạo) — chỉ ghi nhận seed.
            return
        self.seed_tasks[seed] = loop.create_task(self.dial(seed))
        log.info("fleet: thêm seed %s", seed)

    def add_seed(self, seed):
        """Thêm seed (từ discovery/beacon hoặc gateway) và bắt đầu dial.

        Ghép vào ``known_seeds`` để beacon lặp 5 giây không tạo task mới; dial
        của seed đã có tự giữ kết nối và backoff khi rớt.
        """
        seed = (seed or "").strip()
        if not seed:
            return
        self.known_seeds.add(seed)
        self._ensure_seed(seed)

    async def _watch_discovery(self):
        """Thêm seed từ beacon LAN. Discovery tự gọi add_seed khi thấy peer."""
        cfg = self.cfg
        if not _truthy(cfg.get("discovery", "true"), True):
            log.info("fleet: discovery LAN tắt trong cấu hình")
            return

        def on_peer(seed):
            self.add_seed(seed)

        self.discovery = fleet_discovery.Discovery(
            self.self_id,
            cfg.get("port", "8787"),
            discovery_port=cfg.get("discovery_port", "8790"),
            on_peer=on_peer,
        )
        try:
            await self.discovery.start()
        except OSError as e:
            log.warning("fleet: discovery LAN không mở được cổng: %s", e)
            self.discovery = None

    def _gateway_seed(self):
        """Seed gateway công khai. Rỗng thì bỏ qua.

        ``gateway_url`` đặt tay được; không đặt thì suy từ ``public_url`` (host
        này chỉ là agent, không phải gateway). Host ``gateway = true`` là nơi
        phục vụ dashboard — nó không tự gọi vào chính đường tunnel của mình.
        """
        raw = (self.cfg.get("gateway_url") or "").strip()
        if not raw:
            if _truthy(self.cfg.get("gateway", "false"), False):
                return ""
            pub = (self.cfg.get("public_url") or "").strip().rstrip("/")
            if not pub:
                return ""
            return pub.replace("http://", "ws://", 1).replace("https://", "wss://", 1) + "/agent"
        if raw.startswith("ws://") or raw.startswith("wss://"):
            return raw
        if raw.startswith("http://") or raw.startswith("https://"):
            raw = raw.replace("http://", "ws://", 1).replace("https://", "wss://", 1)
        else:
            raw = "wss://" + raw
        return raw.rstrip("/") + "/agent"

    async def run_gossip(self):
        """Seed tĩnh + gateway, và discovery LAN (nếu bật)."""
        seeds = [s for s in (self.cfg.get("peers") or []) if s]
        gateway = self._gateway_seed()
        if gateway and gateway not in seeds:
            seeds.append(gateway)
        for s in seeds:
            self.add_seed(s)

        watcher = asyncio.create_task(self._watch_discovery())

        # Dial task chạy nền; run_gossip giữ event loop và chịu dừng khi huỷ.
        try:
            while True:
                await asyncio.sleep(3600)
        finally:
            watcher.cancel()
            for task in list(self.seed_tasks.values()):
                if not task.done():
                    task.cancel()
            self.seed_tasks.clear()
            if self.discovery is not None:
                await self.discovery.stop()

    # ---------------- nhận kết nối ----------------

    async def handle_connection(self, ws):
        """Một handler cho cả browser và agent.

        Không phân biệt bằng path vì ``ServerConnection`` không lộ request
        một cách ổn định giữa các phiên bản ``websockets``. Thay vào đó:
        gửi view ngay (browser cần), và nếu frame đầu tiên là ``hello`` thì
        chuyển sang chế độ agent. Path đã được kiểm tra token/session ở
        ``process_request`` nên quyền vẫn đúng.
        """
        is_agent = False
        peer_id = None
        self.clients.add(ws)
        try:
            await ws.send(json.dumps(self.view(), ensure_ascii=False))

            async for raw in ws:
                if not is_agent:
                    try:
                        m = json.loads(raw)
                    except (TypeError, ValueError):
                        continue
                    if not isinstance(m, dict) or m.get("type") != "hello":
                        continue

                    is_agent = True
                    peer_id = m.get("node_id")
                    self.clients.discard(ws)

                    if not self.register_peer(peer_id, ws, "inbound"):
                        await ws.close(4001, "duplicate")
                        return

                    await ws.send(
                        json.dumps({"type": "hello", "node_id": self.self_id, "protocol": PROTOCOL})
                    )
                    # Gửi ngay toàn bộ trạng thái đang biết để peer hội tụ.
                    for snap in list(self.nodes.values()):
                        await ws.send(
                            json.dumps({"type": "snap", "hop": 1, "data": snap}, ensure_ascii=False)
                        )
                    continue

                await self.handle_agent_message(raw, ws)
        except Exception:
            pass
        finally:
            self.clients.discard(ws)
            if is_agent and peer_id and self.peers.get(peer_id) is ws:
                self._drop_peer(peer_id)


def _const_eq(a, b):
    """So sánh hằng thời gian, chịu được chuỗi non-ASCII từ request."""
    return hmac.compare_digest(str(a).encode("utf-8"), str(b).encode("utf-8"))


def _authorized(cfg, token_key, path, headers):
    """Kiểm tra token của một endpoint.

    ``token_key`` là "token" (browser) hoặc "agent_token" (gossip). Nếu
    ``agent_token`` chưa đặt thì dùng chung ``token``.
    """
    if token_key == "token":
        tokens = [(cfg.get("token") or "").strip()]
    else:
        tokens = fleet_auth.agent_tokens(cfg)
    tokens = [t for t in tokens if t]
    if not tokens:
        return True
    if not any(tokens):
        return True

    query = path.split("?", 1)[1] if "?" in path else ""
    auth = headers.get("Authorization", "")

    for pair in query.split("&"):
        if pair.startswith("token="):
            supplied = pair[len("token="):]
            if any(_const_eq(supplied, t) for t in tokens):
                return True

    if auth.startswith("Bearer "):
        supplied = auth[7:].strip()
        if any(_const_eq(supplied, t) for t in tokens):
            return True

    return False


def _view_authorized(cfg, path, headers):
    """Cache dành cho browser: token trong URL/Bearer hoặc cookie session.

    Có token thì vào thẳng (không cần OTP) — tiện cho lệnh ``fleet:url``.
    Không có token hợp lệ thì phải có cookie sinh ra từ OTP nếu đã cấu hình
    ``totp_secret``. Không đặt token lẫn ``totp_secret`` mới để mở như cũ;
    đặt ``totp_secret`` mà bỏ trống token thì vẫn bắt OTP.
    """
    token = (cfg.get("token") or "").strip()
    secret = (cfg.get("totp_secret") or "").strip()
    if token:
        if _authorized(cfg, "token", path, headers):
            return True
    elif not secret:
        return True
    if secret and fleet_auth.cookie_valid(cfg, headers):
        return True
    return False


def _login_page(message=""):
    return LOGIN_PAGE.replace("__ERR__", message)


def _login_response(cfg, query, method="GET"):
    """Xử lý /login: hiện form hoặc kiểm mã TOTP rồi đặt cookie session.

    websockets không đọc được body POST trong process_request (Python tự trả
    501), nên form dùng GET với ``?code=``; trang JS vẫn gửi fetch nên mã
    không hiện trên thanh địa chỉ.

    Trả về Response. Thành công: 302 về ``/`` kèm Set-Cookie. Sai mã: 401.
    """
    secret = (cfg.get("totp_secret") or "").strip()
    if not secret:
        return _response(200, "OK", _login_page("Chưa cấu hình OTP").encode("utf-8"),
                         "text/html; charset=utf-8")
    codes = query.get("code") if query else None
    if codes and method == "GET":
        if fleet_auth.verify_totp(secret, codes[0]):
            session = fleet_auth.make_session(secret)
            h = Headers()
            h["Location"] = "/"
            h["Set-Cookie"] = (
                fleet_auth.SESSION_COOKIE + "=" + session
                + "; Path=/; HttpOnly; SameSite=Lax; Max-Age=%d" % fleet_auth.SESSION_TTL
            )
            return Response(302, "Found", h, b"")
        return _response(401, "Unauthorized", _login_page("Mã không đúng, thử lại").encode("utf-8"),
                         "text/html; charset=utf-8")
    return _response(200, "OK", _login_page("").encode("utf-8"), "text/html; charset=utf-8")


async def _run_server(cfg, page):
    store = Store(cfg)
    log.info(
        "fleet: phục vụ tại http://%s:%s (token=%s, seed=%d)",
        cfg["listen"],
        cfg["port"],
        "có" if (cfg.get("token") or "").strip() else "không",
        len(cfg.get("peers") or []),
    )

    async def process_request(connection, request):
        path = request.path
        route = path.split("?", 1)[0]
        query = parse_qs(path.split("?", 1)[1]) if "?" in path else {}

        if route == "/agent":
            if not _authorized(cfg, "agent_token", path, request.headers):
                return _json_response({"error": "unauthorized"}, 401, "Unauthorized")
            return None

        if route == "/login":
            return _login_response(cfg, query, request.method)

        if not _view_authorized(cfg, path, request.headers):
            if route in ("/", "/index.html"):
                return _response(
                    200, "OK", _login_page("Nhập mã 6 số để xem").encode("utf-8"),
                    "text/html; charset=utf-8",
                )
            return _json_response({"error": "unauthorized"}, 401, "Unauthorized")

        if route in ("/", "/index.html"):
            return _response(200, "OK", page.encode("utf-8"), "text/html; charset=utf-8")

        if route == "/api/view":
            return _json_response(store.view())

        if route == "/api/health":
            return _json_response(
                {
                    "ok": True,
                    "nodes": len(store.nodes),
                    "clients": len(store.clients),
                    "peers": len(store.peers),
                }
            )

        if route == "/favicon.ico":
            return _response(204, "No Content", b"", "image/x-icon")

        if route == "/ws":
            return None

        return _json_response({"error": "not found"}, 404, "Not Found")

    tasks = [asyncio.create_task(store.run()), asyncio.create_task(store.run_gossip())]
    try:
        async with serve(
            store.handle_connection,
            cfg["listen"],
            int(cfg["port"]),
            process_request=process_request,
            ping_interval=20,
            ping_timeout=20,
            max_size=MAX_MESSAGE,
        ):
            await asyncio.Future()
    finally:
        for t in tasks:
            t.cancel()


def _effective_listen(cfg):
    """Địa chỉ bind thực tế.

    Discovery LAN cần các máy khác gọi vào được cổng dashboard, mà mặc định
    bind loopback thì không ai vào được. Khi bật discovery (mặc định) VÀ đã
    có token, mở bind ra mọi interface để p2p tự chạy khi chỉ cần bật ductnd.
    Chưa có token thì giữ loopback — không bao giờ phơi dashboard ra LAN mà
    không có auth.
    """
    listen = (cfg.get("listen") or "127.0.0.1").strip()
    token = (cfg.get("token") or "").strip()
    if (
        _truthy(cfg.get("discovery", "true"), True)
        and fleet_snapshot._is_loopback(listen)
        and token
    ):
        return "0.0.0.0"
    return listen


def run(cfg=None):
    """Chạy server ở chế độ blocking (dùng cho thread hoặc CLI)."""
    cfg = cfg or fleet_snapshot.read_config()
    cfg = dict(cfg)
    cfg["listen"] = _effective_listen(cfg)

    # Không cho bind ra ngoài loopback khi chưa đặt token — tránh vô tình
    # phơi dashboard root ra LAN/internet.
    if not fleet_snapshot._is_loopback(cfg["listen"]) and not (cfg.get("token") or "").strip():
        raise RuntimeError(
            "Từ chối bind %s khi chưa đặt token trong %s"
            % (cfg["listen"], fleet_snapshot.FLEET_CONF_PATH)
        )

    page = _page_html()
    asyncio.run(_run_server(cfg, page))
