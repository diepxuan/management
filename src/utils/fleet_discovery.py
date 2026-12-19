#!/usr/bin/env python3
"""Discovery trong LAN cho fleet: UDP broadcast + multicast.

Mỗi agent phát beacon định kỳ và nghe beacon của agent khác trong cùng
broadcast domain. Nghe được thì gọi lại ``on_peer("ip:port")`` để tầng gossip
tự mở kết nối outbound tới peer — không cần cấu hình seed tay.

Chỉ dùng thư viện chuẩn. Gói beacon nhỏ, không chứa token hay dữ liệu host.
"""

import asyncio
import json
import logging
import socket
import struct

try:
    import netifaces
except Exception:  # pragma: no cover - netifaces là dependency sẵn có
    netifaces = None

log = logging.getLogger(__name__)

MULTICAST_GROUP = "239.255.77.87"
BEACON_TYPE = "fleet_beacon"


def broadcast_targets():
    """Địa chỉ broadcast của từng interface + multicast group.

    Gửi 255.255.255.255 chỉ ra được interface theo default route, nên máy có
    nhiều mạng (như dev với 10.0.0.0/24 và 10.10.0.0/24) cần gửi thêm địa chỉ
    broadcast của từng subnet.
    """
    targets = {"255.255.255.255", MULTICAST_GROUP}
    if netifaces is None:
        return sorted(targets)
    try:
        for iface in netifaces.interfaces():
            addrs = netifaces.ifaddresses(iface).get(netifaces.AF_INET, [])
            for a in addrs:
                ip = a.get("addr")
                mask = a.get("netmask")
                if not ip or not mask:
                    continue
                try:
                    i = struct.unpack("!I", socket.inet_aton(ip))[0]
                    m = struct.unpack("!I", socket.inet_aton(mask))[0]
                    b = struct.pack("!I", (i & m) | (~m & 0xFFFFFFFF))
                    targets.add(socket.inet_ntoa(b))
                except OSError:
                    continue
    except Exception:
        pass
    return sorted(targets)


class Discovery:
    """Phát/nghe beacon LAN. ``on_peer`` được gọi khi thấy node khác."""

    def __init__(self, node_id, port, discovery_port=8790, on_peer=None,
                 interval=5.0, multicast_group=MULTICAST_GROUP):
        self.node_id = node_id
        self.port = int(port)
        self.discovery_port = int(discovery_port)
        self.on_peer = on_peer
        self.interval = interval
        self.multicast_group = multicast_group
        self.transport = None
        self.send_sock = None
        self.task = None

    def payload(self):
        return json.dumps(
            {
                "type": BEACON_TYPE,
                "node_id": self.node_id,
                "port": self.port,
                "protocol": 1,
            },
            separators=(",", ":"),
        ).encode("utf-8")

    def announce(self):
        if self.send_sock is None:
            return
        data = self.payload()
        for target in broadcast_targets():
            try:
                self.send_sock.sendto(data, (target, self.discovery_port))
            except OSError:
                continue

    def handle(self, data, addr):
        try:
            msg = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return
        if not isinstance(msg, dict) or msg.get("type") != BEACON_TYPE:
            return
        node_id = msg.get("node_id")
        port = msg.get("port")
        if not node_id or node_id == self.node_id:
            return
        if not isinstance(port, int) or not (1 <= port <= 65535):
            return
        host = addr[0] if isinstance(addr, (tuple, list)) and addr else ""
        if not host:
            return
        if self.on_peer is not None:
            try:
                self.on_peer("%s:%d" % (host, port))
            except Exception:
                log.debug("fleet discovery: on_peer lỗi", exc_info=True)

    async def start(self):
        loop = asyncio.get_running_loop()
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        try:
            mreq = struct.pack(
                "4sl", socket.inet_aton(self.multicast_group), socket.INADDR_ANY
            )
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
        except OSError:
            pass
        sock.bind(("0.0.0.0", self.discovery_port))
        sock.setblocking(False)
        discovery = self

        class _Proto(asyncio.DatagramProtocol):
            def datagram_received(self, data, addr):
                discovery.handle(data, addr)

            def error_received(self, exc):  # pragma: no cover
                log.debug("fleet discovery: %s", exc)

        self.transport, _ = await loop.create_datagram_endpoint(_Proto, sock=sock)

        self.send_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.send_sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        try:
            self.send_sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        except OSError:
            pass

        self.task = asyncio.create_task(self._loop())
        log.info(
            "fleet: discovery LAN trên UDP %d (broadcast + multicast %s)",
            self.discovery_port,
            self.multicast_group,
        )

    async def _loop(self):
        while True:
            self.announce()
            await asyncio.sleep(self.interval)

    async def stop(self):
        if self.task is not None:
            self.task.cancel()
            self.task = None
        if self.transport is not None:
            self.transport.close()
            self.transport = None
        if self.send_sock is not None:
            try:
                self.send_sock.close()
            except OSError:
                pass
            self.send_sock = None
