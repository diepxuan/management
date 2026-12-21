#!/usr/bin/env python3
"""Tests for fleet_discovery: beacon payload + peer callback filtering."""
import asyncio
import json
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))

from utils import fleet_discovery


class TestPayload(unittest.TestCase):
    def test_payload_fields(self):
        d = fleet_discovery.Discovery("node-a", 8787, discovery_port=8790)
        msg = json.loads(d.payload())
        self.assertEqual(msg["type"], fleet_discovery.BEACON_TYPE)
        self.assertEqual(msg["node_id"], "node-a")
        self.assertEqual(msg["port"], 8787)
        self.assertEqual(msg["protocol"], 1)

    def test_payload_has_no_secret(self):
        d = fleet_discovery.Discovery("node-a", 8787)
        text = d.payload().decode()
        self.assertNotIn("token", text)
        self.assertNotIn("secret", text)


class TestHandle(unittest.TestCase):
    def setUp(self):
        self.peers = []
        self.d = fleet_discovery.Discovery(
            "self-node", 8787, on_peer=self.peers.append
        )

    def _beacon(self, **kw):
        msg = {"type": fleet_discovery.BEACON_TYPE, "node_id": "other", "port": 8787}
        msg.update(kw)
        return json.dumps(msg).encode()

    def test_calls_on_peer(self):
        self.d.handle(self._beacon(), ("10.0.0.5", 1234))
        self.assertEqual(self.peers, ["10.0.0.5:8787"])

    def test_ignores_self(self):
        self.d.handle(self._beacon(node_id="self-node"), ("10.0.0.5", 1234))
        self.assertEqual(self.peers, [])

    def test_ignores_wrong_type(self):
        self.d.handle(self._beacon(type="something_else"), ("10.0.0.5", 1234))
        self.assertEqual(self.peers, [])

    def test_ignores_bad_port(self):
        self.d.handle(self._beacon(port=0), ("10.0.0.5", 1234))
        self.d.handle(self._beacon(port="8787"), ("10.0.0.5", 1234))
        self.assertEqual(self.peers, [])

    def test_ignores_garbage(self):
        for bad in (b"", b"junk", b"[]", b'{"type": 1}'):
            self.d.handle(bad, ("10.0.0.5", 1234))
        self.assertEqual(self.peers, [])

    def test_on_peer_exception_does_not_escape(self):
        def boom(_):
            raise RuntimeError("boom")
        self.d.on_peer = boom
        self.d.handle(self._beacon(), ("10.0.0.5", 1234))


class TestBroadcastTargets(unittest.TestCase):
    def test_includes_global_broadcast_and_multicast(self):
        targets = fleet_discovery.broadcast_targets()
        self.assertIn("255.255.255.255", targets)
        self.assertIn(fleet_discovery.MULTICAST_GROUP, targets)

    def test_subnet_broadcast_from_netifaces(self):
        fake = {
            "eth0": {2: [{"addr": "10.0.0.5", "netmask": "255.255.255.0"}]},
        }
        with patch.object(fleet_discovery, "netifaces") as nf:
            nf.interfaces.return_value = ["eth0"]
            nf.AF_INET = 2
            nf.ifaddresses.side_effect = lambda name: fake[name]
            targets = fleet_discovery.broadcast_targets()
        self.assertIn("10.0.0.255", targets)


class TestLifecycle(unittest.TestCase):
    def test_announce_without_socket_is_noop(self):
        d = fleet_discovery.Discovery("n", 8787)
        d.announce()

    def test_start_stop_on_free_port(self):
        """Mở rồi đóng được UDP discovery, không rò rỉ socket."""
        d = fleet_discovery.Discovery("self", 8787, discovery_port=0)
        # port 0 cho hệ thống chọn cổng còn trống; bind vẫn phải thành công
        async def go():
            await d.start()
            self.assertIsNotNone(d.transport)
            await d.stop()
            self.assertIsNone(d.transport)
        asyncio.run(go())


if __name__ == "__main__":
    unittest.main()


class TestQr(unittest.TestCase):
    def test_qr_dung_secret_co_dinh(self):
        from utils import fleet_serve
        uri = fleet_serve.otpauth_uri()
        self.assertIn("otpauth://totp/", uri)
        self.assertIn("secret=" + fleet_serve.fleet_auth.TOTP_SECRET, uri)

    def test_qr_render_khong_lam_chet_khi_thieu_segno(self):
        from utils import fleet_serve
        import builtins
        real_import = builtins.__import__

        def fake_import(name, *args, **kwargs):
            if name == "segno":
                raise ImportError("no segno")
            return real_import(name, *args, **kwargs)

        with patch.object(builtins, "__import__", side_effect=fake_import):
            self.assertEqual(fleet_serve.render_qr("otpauth://totp/x"), "")
