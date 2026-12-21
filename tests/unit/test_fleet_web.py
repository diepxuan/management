#!/usr/bin/env python3
"""Tests cho fleet_web — server HTTP/WebSocket của dashboard.

Cần websockets>=12 (dùng API ``websockets.asyncio.server``). Nếu môi trường
chỉ có bản cũ hơn thì bỏ qua, không làm đỏ cả suite.
"""
import json
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))

from utils import fleet_snapshot

try:
    from utils import fleet_web
    from websockets.datastructures import Headers

    HAS_WS = True
except ImportError:  # pragma: no cover
    fleet_web = None
    Headers = None
    HAS_WS = False


@unittest.skipUnless(HAS_WS, "cần websockets>=12")
class TestAgentAuthorized(unittest.TestCase):
    def _headers(self, **kw):
        h = Headers()
        for k, v in kw.items():
            h[k.replace("_", "-")] = v
        return h

    def test_agent_token_suy_tu_secret_chung(self):
        from utils import fleet_auth

        token = fleet_auth.agent_token()
        self.assertTrue(
            fleet_web._agent_authorized("/agent", self._headers(Authorization="Bearer " + token))
        )
        self.assertTrue(fleet_web._agent_authorized("/agent?token=" + token, self._headers()))

    def test_khong_token_bi_tu_choi(self):
        self.assertFalse(fleet_web._agent_authorized("/agent", self._headers()))
        self.assertFalse(fleet_web._agent_authorized("/agent?token=sai", self._headers()))
        self.assertFalse(
            fleet_web._agent_authorized("/agent", self._headers(Authorization="Bearer sai"))
        )

    def test_cookie_browser_khong_mo_agent(self):
        from utils import fleet_auth

        session = fleet_auth.make_session(fleet_auth.TOTP_SECRET)
        self.assertFalse(
            fleet_web._agent_authorized("/agent", self._headers(Cookie="fleet_session=" + session))
        )


@unittest.skipUnless(HAS_WS, "cần websockets>=12")
class TestStore(unittest.TestCase):
    def setUp(self):
        fleet_snapshot._STATIC.clear()
        os.environ["DUCTN_NODE_ID"] = "store-test"

    def tearDown(self):
        fleet_snapshot._STATIC.clear()
        os.environ.pop("DUCTN_NODE_ID", None)

    def _cfg(self, **kw):
        cfg = {"listen": "0.0.0.0", "port": "8787", "interval": "3"}
        cfg.update(kw)
        return cfg

    def test_view_rong_khi_chua_co_du_lieu(self):
        view = fleet_web.Store(self._cfg()).view()
        self.assertEqual(view["count"], 0)
        self.assertEqual(view["nodes"], [])
        self.assertEqual(view["gateway"], "store-test")

    def test_view_danh_dau_stale_theo_tuoi(self):
        import time

        store = fleet_web.Store(self._cfg())
        store.nodes["a"] = {"node_id": "a", "hostname": "a", "ts": time.time(), "role": "vps"}
        store.nodes["b"] = {"node_id": "b", "hostname": "b", "ts": time.time() - 600, "role": "vps"}

        view = store.view()
        by_id = {n["node_id"]: n for n in view["nodes"]}
        self.assertFalse(by_id["a"]["stale"])
        self.assertTrue(by_id["b"]["stale"])
        # node cũ vẫn phải còn trong view, chỉ bị đánh dấu
        self.assertEqual(view["count"], 2)

    def test_node_pve_duoc_xep_truoc(self):
        import time

        store = fleet_web.Store(self._cfg())
        now = time.time()
        store.nodes["1"] = {"node_id": "1", "hostname": "z-vps", "ts": now, "role": "vps"}
        store.nodes["2"] = {"node_id": "2", "hostname": "a-pve", "ts": now, "role": "pve"}
        view = store.view()
        self.assertEqual(view["nodes"][0]["role"], "pve")

    def test_json_hop_le(self):
        store = fleet_web.Store(self._cfg())
        json.dumps(store.view())

    def test_interval_hong_dung_mac_dinh(self):
        store = fleet_web.Store(self._cfg(interval="khong-phai-so"))
        self.assertEqual(store.interval, 3)


@unittest.skipUnless(HAS_WS, "cần websockets>=12")
class TestPage(unittest.TestCase):
    def test_doc_duoc_trang(self):
        html = fleet_web._page_html()
        self.assertIn("<!DOCTYPE html>", html)
        self.assertIn("ductn fleet", html)

    def test_trang_khong_tham_chieu_tai_nguyen_ngoai(self):
        """Trang phải tự chứa, không gọi CDN — chạy được trong LAN kín."""
        html = fleet_web._page_html()
        self.assertNotIn("cdn.jsdelivr", html)
        self.assertNotIn("unpkg.com", html)


@unittest.skipUnless(HAS_WS, "cần websockets>=12")
class TestBindGuard(unittest.TestCase):
    def test_luon_bind_moi_interface(self):
        self.assertEqual(fleet_web._effective_listen({"listen": "127.0.0.1"}), "0.0.0.0")

    def test_run_khong_raise_voi_cau_hinh_mac_dinh(self):
        """Không còn token: run() vẫn phải bind được, chỉ dừng sau đó."""
        cfg = {"listen": "127.0.0.1", "port": "8787"}
        with patch.object(fleet_web, "_run_server", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                fleet_web.run(cfg)


@unittest.skipUnless(HAS_WS, "cần websockets>=12")
class TestServiceHook(unittest.TestCase):
    """Dashboard phải là phụ: không làm chết daemon."""

    def test_bat_mac_dinh_thi_co_mo(self):
        from utils import service

        with patch.object(fleet_snapshot, "read_config", return_value={"enabled": "true"}), \
             patch("threading.Thread") as th:
            service._start_fleet_web()
            th.assert_called_once()

    def test_loi_khi_khoi_dong_khong_lam_chet_service(self):
        from utils import service

        with patch.object(fleet_snapshot, "read_config", side_effect=RuntimeError("boom")):
            service._start_fleet_web()


@unittest.skipUnless(HAS_WS, "cần websockets>=12")
class TestGossipMerge(unittest.TestCase):
    def setUp(self):
        fleet_snapshot._STATIC.clear()
        os.environ["DUCTN_NODE_ID"] = "self-node"
        self.store = fleet_web.Store({"interval": "3", "hop_limit": "3"})

    def tearDown(self):
        fleet_snapshot._STATIC.clear()
        os.environ.pop("DUCTN_NODE_ID", None)

    def test_nhan_ban_moi_hon(self):
        self.assertTrue(self.store.merge({"node_id": "a", "seq": 2, "ts": 100}))
        self.assertFalse(self.store.merge({"node_id": "a", "seq": 1, "ts": 99}))

    def test_bo_qua_ban_cu(self):
        self.store.merge({"node_id": "a", "seq": 5, "ts": 100})
        self.assertFalse(self.store.merge({"node_id": "a", "seq": 4, "ts": 100}))

    def test_node_restart_seq_ve_1_van_nhan(self):
        """Restart làm seq quay về 1; nếu chỉ so seq thì node bị đóng băng."""
        self.store.merge({"node_id": "a", "seq": 900, "ts": 100})
        self.assertTrue(self.store.merge({"node_id": "a", "seq": 1, "ts": 200}))

    def test_thieu_node_id_bi_tu_choi(self):
        self.assertFalse(self.store.merge({"seq": 1, "ts": 1}))
        self.assertFalse(self.store.merge(None))

    def test_view_co_peer_va_gateway(self):
        v = self.store.view()
        self.assertEqual(v["gateway"], "self-node")
        self.assertEqual(v["peers"], [])
        self.assertIn("origins", v)
        self.assertIn("peers_configured", v)


class TestFleetUrl(unittest.TestCase):
    """fleet:url in URL công khai đã học; chưa học thì localhost."""

    def setUp(self):
        from utils import fleet_serve
        self.build = fleet_serve.build_url

    def test_dung_origin_da_hoc(self):
        self.assertEqual(self.build(["https://fleet.diepxuan.io.vn"]), "https://fleet.diepxuan.io.vn")

    def test_khong_co_origin_thi_localhost(self):
        self.assertEqual(self.build([]), "http://127.0.0.1:8787")

    def test_bootstrap_luon_co(self):
        from utils import fleet_origins
        urls = fleet_origins.OriginStore("").urls()
        self.assertEqual(urls[0], "https://fleet.diepxuan.io.vn")


@unittest.skipUnless(HAS_WS, "cần websockets>=12")
class TestViewGuests(unittest.TestCase):
    """View phải gộp khách PVE, không nhân bản theo số node."""

    def setUp(self):
        fleet_snapshot._STATIC.clear()
        os.environ["DUCTN_NODE_ID"] = "self"
        self.store = fleet_web.Store({"interval": "3", "hop_limit": "3"})

    def tearDown(self):
        fleet_snapshot._STATIC.clear()
        os.environ.pop("DUCTN_NODE_ID", None)

    def _snap(self, nid, ts, guests, seq=1):
        return {"node_id": nid, "hostname": nid, "ts": ts, "seq": seq,
                "role": "pve", "guests": guests}

    def test_gop_khach_tu_nhieu_node_pve(self):
        g = [{"vmid": 100, "name": "a", "type": "lxc", "node": "pve1", "status": "running"},
             {"vmid": 101, "name": "b", "type": "lxc", "node": "pve1", "status": "running"}]
        now = __import__("time").time()
        # Hai node PVE cùng báo cả cluster -> mỗi vmid chỉ được xuất hiện một lần
        self.store.merge(self._snap("pve1", now, g))
        self.store.merge(self._snap("pve3", now, g))

        v = self.store.view()
        self.assertEqual(len(v["guests"]), 2)
        self.assertEqual(sorted(x["vmid"] for x in v["guests"]), [100, 101])

    def test_node_khong_mang_guests_rieng(self):
        now = __import__("time").time()
        self.store.merge(self._snap("pve1", now, [{"vmid": 1, "name": "x", "type": "lxc"}]))
        node = [n for n in self.store.view()["nodes"] if n["node_id"] == "pve1"][0]
        self.assertNotIn("guests", node, "guests phải được gom lên top-level")
        self.assertEqual(node["guest_count"], 1)

    def test_lay_ban_tuoi_hon_khi_trung_vmid(self):
        now = __import__("time").time()
        self.store.merge(self._snap("pve1", now - 10, [{"vmid": 7, "name": "cu", "type": "lxc", "node": "pve1"}]))
        self.store.merge(self._snap("pve3", now, [{"vmid": 7, "name": "moi", "type": "lxc", "node": "pve3"}]))
        g = [x for x in self.store.view()["guests"] if x["vmid"] == 7][0]
        self.assertEqual(g["name"], "moi")

    def test_guest_co_age_va_stale(self):
        now = __import__("time").time()
        self.store.merge(self._snap("pve1", now - 100, [{"vmid": 9, "name": "z", "type": "lxc"}]))
        g = [x for x in self.store.view()["guests"] if x["vmid"] == 9][0]
        self.assertTrue(g["stale"])
        self.assertGreater(g["age"], 50)

    def test_gioi_han_message_du_lon_cho_cluster_lon(self):
        """400 khách cho ra view ~100 KB. Đặt 64 KB như bản đầu sẽ làm hub
        nhận 1009 message too big và không bao giờ thấy node PVE."""
        self.assertGreaterEqual(fleet_web.MAX_MESSAGE, 1024 * 1024)


class FakeWS:
    """WebSocket giả để test forward mà không cần mạng."""

    def __init__(self):
        self.sent = []
        self.closed = None

    async def send(self, data):
        self.sent.append(json.loads(data))

    async def close(self, code=1000, reason=""):
        self.closed = (code, reason)

    def payloads(self, kind=None):
        return [m for m in self.sent if kind is None or m.get("type") == kind]


@unittest.skipUnless(HAS_WS, "cần websockets>=12")
class TestGossipLinks(unittest.TestCase):
    def setUp(self):
        fleet_snapshot._STATIC.clear()
        os.environ["DUCTN_NODE_ID"] = "aaa"
        self.store = fleet_web.Store({"interval": "3", "hop_limit": "3"})

    def tearDown(self):
        fleet_snapshot._STATIC.clear()
        os.environ.pop("DUCTN_NODE_ID", None)

    def test_tu_choi_ket_noi_voi_chinh_minh(self):
        self.assertFalse(self.store.register_peer("aaa", FakeWS(), "inbound"))

    def test_chi_giu_mot_ket_noi_moi_peer(self):
        self.assertTrue(self.store.register_peer("zzz", FakeWS(), "inbound"))
        # cùng hướng -> trùng, đóng
        self.assertFalse(self.store.register_peer("zzz", FakeWS(), "inbound"))

    def test_huong_uu_tien_la_ben_id_nho_hon_dial(self):
        # self=aaa < peer=zzz -> ta là bên dial
        self.assertEqual(self.store._preferred_direction("zzz"), "outbound")

    def test_hai_ben_tinh_ra_cung_mot_huong(self):
        os.environ["DUCTN_NODE_ID"] = "zzz"
        fleet_snapshot._STATIC.clear()
        other = fleet_web.Store({"interval": "3", "hop_limit": "3", "peers": []})
        # aaa thấy mình là outbound, zzz thấy mình là inbound -> khớp nhau
        self.assertEqual(self.store._preferred_direction("zzz"), "outbound")
        self.assertEqual(other._preferred_direction("aaa"), "inbound")

    def test_thay_the_khi_dung_huong_uu_tien(self):
        self.assertTrue(self.store.register_peer("zzz", FakeWS(), "inbound"))
        # hướng ưu tiên là outbound -> kết nối mới được giữ
        self.assertTrue(self.store.register_peer("zzz", FakeWS(), "outbound"))
        self.assertEqual(self.store.direction["zzz"], "outbound")

    def test_peer_url_them_agent_khi_thieu_path(self):
        self.assertEqual(self.store._peer_url("10.0.0.5:8787"), "ws://10.0.0.5:8787/agent")

    def test_peer_url_giu_nguyen_url_day_du(self):
        u = "wss://fleet.diepxuan.io.vn/agent"
        self.assertEqual(self.store._peer_url(u), u)

    def test_ssl_none_voi_ws_thuong(self):
        self.assertIsNone(self.store._peer_ssl("ws://10.0.0.5:8787/agent"))


@unittest.skipUnless(HAS_WS, "cần websockets>=12")
class TestGossipForward(unittest.TestCase):
    def setUp(self):
        fleet_snapshot._STATIC.clear()
        os.environ["DUCTN_NODE_ID"] = "self"
        self.store = fleet_web.Store({"interval": "3", "hop_limit": "3"})

    def tearDown(self):
        fleet_snapshot._STATIC.clear()
        os.environ.pop("DUCTN_NODE_ID", None)

    def _run(self, coro):
        import asyncio

        return asyncio.run(coro)

    def test_forward_cho_peer_khac_va_tang_hop(self):
        sender, other = FakeWS(), FakeWS()
        self.store.register_peer("p1", sender, "inbound")
        self.store.register_peer("p2", other, "inbound")

        msg = json.dumps({"type": "snap", "hop": 0, "data": {"node_id": "x", "seq": 1, "ts": 10}})
        self._run(self.store.handle_agent_message(msg, sender))

        got = other.payloads("snap")
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["hop"], 1)

    def test_khong_gui_lai_cho_noi_vua_gui(self):
        sender = FakeWS()
        self.store.register_peer("p1", sender, "inbound")
        msg = json.dumps({"type": "snap", "hop": 0, "data": {"node_id": "x", "seq": 1, "ts": 10}})
        self._run(self.store.handle_agent_message(msg, sender))
        self.assertEqual(sender.payloads("snap"), [])

    def test_hop_vuot_gioi_han_thi_bo(self):
        sender, other = FakeWS(), FakeWS()
        self.store.register_peer("p1", sender, "inbound")
        self.store.register_peer("p2", other, "inbound")
        msg = json.dumps({"type": "snap", "hop": 9, "data": {"node_id": "x", "seq": 1, "ts": 10}})
        self._run(self.store.handle_agent_message(msg, sender))
        self.assertEqual(other.payloads("snap"), [])

    def test_ban_trung_khong_forward_lai(self):
        sender, other = FakeWS(), FakeWS()
        self.store.register_peer("p1", sender, "inbound")
        self.store.register_peer("p2", other, "inbound")
        data = {"node_id": "x", "seq": 5, "ts": 10}
        self._run(self.store.handle_agent_message(json.dumps({"type": "snap", "hop": 0, "data": data}), sender))
        self._run(self.store.handle_agent_message(json.dumps({"type": "snap", "hop": 0, "data": data}), sender))
        self.assertEqual(len(other.payloads("snap")), 1)

    def test_frame_hong_khong_lam_chet(self):
        sender = FakeWS()
        self.store.register_peer("p1", sender, "inbound")
        for bad in ("khong-phai-json", "[]", '{"type":"la"}'):
            self._run(self.store.handle_agent_message(bad, sender))


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(HAS_WS, "cần websockets>=12")
class TestLoginAndCookie(unittest.TestCase):
    def setUp(self):
        from utils import fleet_auth
        self.auth = fleet_auth
        self.secret = fleet_auth.TOTP_SECRET

    def _headers(self, **kw):
        h = Headers()
        for k, v in kw.items():
            h[k.replace("_", "-")] = v
        return h

    def _code(self):
        return self.auth.totp_code(self.secret)

    def test_login_page_when_no_cookie(self):
        r = fleet_web._login_response({}, "GET")
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"Google Authenticator", r.body)
        self.assertNotIn(b"token=", r.body)

    def test_login_with_valid_code_sets_cookie(self):
        r = fleet_web._login_response({"code": [self._code()]}, "GET")
        self.assertEqual(r.status_code, 302)
        cookie = r.headers.get("Set-Cookie", "")
        self.assertIn("fleet_session=v1.", cookie)
        self.assertIn("HttpOnly", cookie)

    def test_login_with_wrong_code_rejected(self):
        r = fleet_web._login_response({"code": ["000000"]}, "GET")
        self.assertEqual(r.status_code, 401)
        self.assertEqual(r.headers.get("Set-Cookie"), None)

    def test_view_khong_co_cookie_bi_tu_choi_ke_ca_token_url(self):
        self.assertFalse(fleet_web._view_authorized(self._headers()))
        self.assertFalse(
            fleet_web._view_authorized(self._headers(Authorization="Bearer x"))
        )

    def test_view_with_valid_cookie_allowed(self):
        session = self.auth.make_session(self.secret)
        h = self._headers(Cookie="fleet_session=" + session)
        self.assertTrue(fleet_web._view_authorized(h))

    def test_view_with_forged_cookie_denied(self):
        h = self._headers(Cookie="fleet_session=v1.9999999999.deadbeef")
        self.assertFalse(fleet_web._view_authorized(h))

    def test_cookie_secret_khac_bi_tu_choi(self):
        session = self.auth.make_session(self.auth.generate_secret())
        h = self._headers(Cookie="fleet_session=" + session)
        self.assertFalse(fleet_web._view_authorized(h))


@unittest.skipUnless(HAS_WS, "cần websockets>=12")
class TestSeedsAndDiscovery(unittest.TestCase):
    def setUp(self):
        fleet_snapshot._STATIC.clear()
        os.environ["DUCTN_NODE_ID"] = "self-node"
        os.environ["DUCTN_FLEET_STATE_PATH"] = os.path.join(
            __import__("tempfile").mkdtemp(), "origins.json"
        )
        self.store = fleet_web.Store({"interval": "3", "hop_limit": "3"})

    def tearDown(self):
        fleet_snapshot._STATIC.clear()
        os.environ.pop("DUCTN_NODE_ID", None)
        os.environ.pop("DUCTN_FLEET_STATE_PATH", None)

    def test_add_seed_tu_discovery(self):
        self.store.add_seed("10.0.0.9:8787")
        self.assertIn("10.0.0.9:8787", self.store.known_seeds)
        self.assertIn("10.0.0.9:8787", self.store.view()["seeds"])

    def test_add_seed_idempotent(self):
        import asyncio

        async def go():
            self.store.add_seed("10.0.0.9:8787")
            task = self.store.seed_tasks["10.0.0.9:8787"]
            self.store.add_seed("10.0.0.9:8787")
            self.assertIs(self.store.seed_tasks["10.0.0.9:8787"], task)
            for t in list(self.store.seed_tasks.values()):
                t.cancel()

        asyncio.run(go())

    def test_seeds_gop_discovery_va_origin(self):
        self.store.add_seed("10.0.0.9:8787")
        self.store.add_seed("wss://g.example/agent")
        seeds = self.store._seeds()
        self.assertIn("10.0.0.9:8787", seeds)
        self.assertIn("wss://g.example/agent", seeds)

    def test_hoc_origin_tu_request_loopback(self):
        headers = Headers()
        headers["Host"] = "fleet.example.vn"
        headers["X-Forwarded-Proto"] = "https"
        self.assertTrue(self.store.record_origin(headers, "127.0.0.1"))
        self.assertIn("https://fleet.example.vn", self.store.origins.urls())

    def test_khong_hoc_origin_tu_request_lan(self):
        headers = Headers()
        headers["Host"] = "fleet.example.vn"
        self.assertFalse(self.store.record_origin(headers, "10.0.0.5"))
        self.assertNotIn("https://fleet.example.vn", self.store.origins.urls())

    def test_origin_bootstrap_duoc_dial(self):
        seeds = self.store._origin_seeds()
        self.assertIn("wss://fleet.diepxuan.io.vn/agent", seeds)

    def test_origin_chi_do_chinh_minh_phuc_vu_thi_khong_tu_dial(self):
        self.store.origins.record("https://fleet.example.vn", "self-node")
        seeds = self.store._origin_seeds()
        self.assertNotIn("wss://fleet.example.vn/agent", seeds)

    def test_is_own_origin(self):
        self.store.origins.record("https://self.example.vn", "self-node")
        self.assertTrue(self.store._is_own_origin("wss://self.example.vn/agent"))
        self.store.origins.record("https://shared.example.vn", "self-node")
        self.store.origins.record("https://shared.example.vn", "other-node")
        self.assertFalse(self.store._is_own_origin("wss://shared.example.vn/agent"))
        self.assertFalse(self.store._is_own_origin("wss://unknown.example.vn/agent"))

    def test_origin_do_node_khac_phuc_vu_thi_dial(self):
        self.store.origins.record("https://fleet.example.vn", "other-node")
        seeds = self.store._origin_seeds()
        self.assertIn("wss://fleet.example.vn/agent", seeds)

    def test_origin_gossip_gop_va_forward(self):
        import asyncio

        sender, other = FakeWS(), FakeWS()
        self.store.register_peer("p1", sender, "inbound")
        self.store.register_peer("p2", other, "inbound")
        msg = json.dumps({
            "type": "origins", "hop": 0,
            "origins": [{"url": "https://g2.example.vn", "node_id": "n2",
                         "ts": __import__("time").time()}],
        })
        asyncio.run(self.store.handle_agent_message(msg, sender))
        self.assertIn("https://g2.example.vn", self.store.origins.urls())
        got = other.payloads("origins")
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["hop"], 1)
