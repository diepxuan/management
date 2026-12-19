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
class TestAuthorized(unittest.TestCase):
    def _cfg(self, token=""):
        return {"token": token, "listen": "127.0.0.1", "port": "8787"}

    def _headers(self, **kw):
        h = Headers()
        for k, v in kw.items():
            h[k.replace("_", "-")] = v
        return h

    def test_khong_dat_token_thi_cho_qua(self):
        self.assertTrue(fleet_web._authorized(self._cfg(""), "token", "/api/view", self._headers()))

    def test_co_token_thi_bat_buoc(self):
        cfg = self._cfg("abc")
        self.assertFalse(fleet_web._authorized(cfg, "token", "/api/view", self._headers()))
        self.assertFalse(fleet_web._authorized(cfg, "token", "/api/view?token=sai", self._headers()))

    def test_token_dung_trong_query(self):
        cfg = self._cfg("abc")
        self.assertTrue(fleet_web._authorized(cfg, "token", "/api/view?token=abc", self._headers()))

    def test_token_dung_trong_bearer(self):
        cfg = self._cfg("abc")
        self.assertTrue(
            fleet_web._authorized(
                cfg, "token", "/api/view", self._headers(Authorization="Bearer abc")
            )
        )

    def test_token_rong_khong_khop(self):
        cfg = self._cfg("abc")
        self.assertFalse(fleet_web._authorized(cfg, "token", "/api/view?token=", self._headers()))

    def test_agent_token_rieng(self):
        """Token gossip tách khỏi token xem: lộ token xem không vào được /agent."""
        cfg = {"token": "view-tok", "agent_token": "agent-tok"}
        self.assertFalse(
            fleet_web._authorized(cfg, "agent_token", "/agent?token=view-tok", self._headers())
        )
        self.assertTrue(
            fleet_web._authorized(cfg, "agent_token", "/agent?token=agent-tok", self._headers())
        )

    def test_thieu_agent_token_thi_dung_token_chung(self):
        cfg = {"token": "chung", "agent_token": ""}
        self.assertTrue(
            fleet_web._authorized(cfg, "agent_token", "/agent?token=chung", self._headers())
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
        cfg = {"listen": "127.0.0.1", "port": "8787", "token": "", "peers": [], "interval": "3"}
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
    def test_tu_choi_bind_ra_ngoai_khi_chua_co_token(self):
        cfg = {"listen": "0.0.0.0", "port": "8787", "token": "", "peers": []}
        with self.assertRaises(RuntimeError):
            fleet_web.run(cfg)

    def test_cho_phep_bind_loopback_khong_token(self):
        """Không được raise ở bước kiểm tra; dừng ngay sau đó để không mở cổng."""
        cfg = {"listen": "127.0.0.1", "port": "8787", "token": "", "peers": []}
        with patch.object(fleet_web, "_run_server", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                fleet_web.run(cfg)


@unittest.skipUnless(HAS_WS, "cần websockets>=12")
class TestServiceHook(unittest.TestCase):
    """Dashboard phải là phụ: tắt được, và không làm chết daemon."""

    def test_tat_qua_config_thi_khong_mo_cong(self):
        from utils import service

        with patch.object(fleet_snapshot, "read_config", return_value={"enabled": "false"}):
            with patch("threading.Thread") as th:
                service._start_fleet_web()
                th.assert_not_called()

    def test_loi_khi_khoi_dong_khong_lam_chet_service(self):
        from utils import service

        with patch.object(fleet_snapshot, "read_config", side_effect=RuntimeError("boom")):
            # Không được raise ra ngoài
            service._start_fleet_web()

    def test_bat_mac_dinh_thi_co_mo(self):
        from utils import service

        with patch.object(fleet_snapshot, "read_config", return_value={"enabled": "true"}), \
             patch("threading.Thread") as th:
            service._start_fleet_web()
            th.assert_called_once()


@unittest.skipUnless(HAS_WS, "cần websockets>=12")
class TestGossipMerge(unittest.TestCase):
    def setUp(self):
        fleet_snapshot._STATIC.clear()
        os.environ["DUCTN_NODE_ID"] = "self-node"
        self.store = fleet_web.Store({"interval": "3", "hop_limit": "3", "peers": []})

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
        self.assertIn("peers_configured", v)


class TestFleetUrl(unittest.TestCase):
    """fleet:url phải in ra URL mở được bằng trình duyệt."""

    def setUp(self):
        from utils import fleet_serve
        self.build = fleet_serve.build_url

    def test_dung_public_url_khi_co(self):
        u = self.build({"public_url": "https://fleet.diepxuan.io.vn", "token": "t1"})
        self.assertEqual(u, "https://fleet.diepxuan.io.vn?token=t1")

    def test_bo_dau_gach_cheo_cuoi(self):
        u = self.build({"public_url": "https://fleet.diepxuan.io.vn/", "token": "t1"})
        self.assertEqual(u, "https://fleet.diepxuan.io.vn?token=t1")

    def test_khong_co_public_url_thi_dung_listen_va_port(self):
        u = self.build({"listen": "127.0.0.1", "port": "8787", "token": ""})
        self.assertEqual(u, "http://127.0.0.1:8787")

    def test_bind_0_0_0_0_khong_go_vao_duoc_trinh_duyet(self):
        u = self.build({"listen": "0.0.0.0", "port": "9000", "token": ""})
        self.assertEqual(u, "http://127.0.0.1:9000")

    def test_no_token_khi_chua_dat(self):
        u = self.build({"public_url": "https://x.vn", "token": ""})
        self.assertEqual(u, "https://x.vn")

    def test_no_token_khi_yeu_cau(self):
        u = self.build({"public_url": "https://x.vn", "token": "abc"}, with_token=False)
        self.assertEqual(u, "https://x.vn")

    def test_token_duoc_ma_hoa(self):
        u = self.build({"public_url": "https://x.vn", "token": "a b&c"})
        self.assertNotIn(" ", u)
        self.assertIn("token=a%20b%26c", u)

    def test_public_url_da_co_san_query(self):
        u = self.build({"public_url": "https://x.vn/p?k=1", "token": "t"})
        self.assertEqual(u, "https://x.vn/p?k=1&token=t")

    def test_read_config_doc_public_url(self):
        import tempfile
        from utils import fleet_snapshot
        with tempfile.NamedTemporaryFile("w", suffix=".conf", delete=False) as f:
            f.write("[fleet]\npublic_url = https://fleet.diepxuan.io.vn\ntoken = abc\n")
            path = f.name
        old = os.environ.get("DUCTN_FLEET_CONF")
        os.environ["DUCTN_FLEET_CONF"] = path
        try:
            cfg = fleet_snapshot.read_config()
            self.assertEqual(cfg["public_url"], "https://fleet.diepxuan.io.vn")
            self.assertEqual(self.build(cfg), "https://fleet.diepxuan.io.vn?token=abc")
        finally:
            if old is None:
                os.environ.pop("DUCTN_FLEET_CONF", None)
            else:
                os.environ["DUCTN_FLEET_CONF"] = old
            os.unlink(path)


@unittest.skipUnless(HAS_WS, "cần websockets>=12")
class TestViewGuests(unittest.TestCase):
    """View phải gộp khách PVE, không nhân bản theo số node."""

    def setUp(self):
        fleet_snapshot._STATIC.clear()
        os.environ["DUCTN_NODE_ID"] = "self"
        self.store = fleet_web.Store({"interval": "3", "hop_limit": "3", "peers": []})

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
        self.store = fleet_web.Store({"interval": "3", "hop_limit": "3", "peers": []})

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
        self.store = fleet_web.Store({"interval": "3", "hop_limit": "3", "peers": []})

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
        self.secret = fleet_auth.generate_secret()
        self.cfg = {
            "token": "view-tok",
            "agent_token": "agent-tok",
            "totp_secret": self.secret,
            "listen": "127.0.0.1",
            "port": "8787",
        }

    def _headers(self, **kw):
        h = Headers()
        for k, v in kw.items():
            h[k.replace("_", "-")] = v
        return h

    def _code(self):
        return self.auth.totp_code(self.secret)

    def test_login_page_when_no_cookie(self):
        r = fleet_web._login_response(self.cfg, {}, "GET")
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"Google Authenticator", r.body)
        self.assertNotIn(b"token=", r.body)

    def test_login_with_valid_code_sets_cookie(self):
        r = fleet_web._login_response(self.cfg, {"code": [self._code()]}, "GET")
        self.assertEqual(r.status_code, 302)
        cookie = r.headers.get("Set-Cookie", "")
        self.assertIn("fleet_session=v1.", cookie)
        self.assertIn("HttpOnly", cookie)

    def test_login_with_wrong_code_rejected(self):
        r = fleet_web._login_response(self.cfg, {"code": ["000000"]}, "GET")
        self.assertEqual(r.status_code, 401)
        self.assertEqual(r.headers.get("Set-Cookie"), None)

    def test_login_without_secret_configured(self):
        cfg = {"token": "x", "totp_secret": ""}
        r = fleet_web._login_response(cfg, {"code": ["123456"]}, "GET")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Chưa cấu hình OTP", r.body.decode())

    def test_view_token_still_works_without_cookie(self):
        """URL kèm token vẫn vào thẳng — đúng như yêu cầu."""
        self.assertTrue(
            fleet_web._view_authorized(self.cfg, "/api/view?token=view-tok", self._headers())
        )

    def test_view_without_token_or_cookie_denied(self):
        self.assertFalse(fleet_web._view_authorized(self.cfg, "/api/view", self._headers()))
        # token sai thì không được đi đường cookie
        self.assertFalse(
            fleet_web._view_authorized(self.cfg, "/api/view?token=sai", self._headers())
        )

    def test_view_with_valid_cookie_allowed(self):
        session = self.auth.make_session(self.secret)
        h = self._headers(Cookie="fleet_session=" + session)
        self.assertTrue(fleet_web._view_authorized(self.cfg, "/api/view", h))

    def test_view_with_forged_cookie_denied(self):
        h = self._headers(Cookie="fleet_session=v1.9999999999.deadbeef")
        self.assertFalse(fleet_web._view_authorized(self.cfg, "/api/view", h))

    def test_khong_dat_token_lan_secret_giu_hanh_vi_mo(self):
        cfg = {"token": "", "totp_secret": ""}
        self.assertTrue(fleet_web._view_authorized(cfg, "/api/view", self._headers()))

    def test_dat_secret_ma_bo_trong_token_van_bat_otp(self):
        """Có totp_secret thì không token vẫn phải qua cookie OTP."""
        cfg = {"token": "", "totp_secret": self.secret}
        self.assertFalse(fleet_web._view_authorized(cfg, "/api/view", self._headers()))
        session = self.auth.make_session(self.secret)
        self.assertTrue(
            fleet_web._view_authorized(
                cfg, "/api/view", self._headers(Cookie="fleet_session=" + session)
            )
        )

    def test_agent_endpoint_ignores_browser_cookie(self):
        """Cookie browser không được mở /agent; /agent chỉ nhận agent_token."""
        session = self.auth.make_session(self.secret)
        h = self._headers(Cookie="fleet_session=" + session)
        self.assertFalse(fleet_web._authorized(self.cfg, "agent_token", "/agent", h))
        self.assertTrue(
            fleet_web._authorized(self.cfg, "agent_token", "/agent?token=agent-tok", h)
        )


@unittest.skipUnless(HAS_WS, "cần websockets>=12")
class TestSeedsAndDiscovery(unittest.TestCase):
    def setUp(self):
        fleet_snapshot._STATIC.clear()
        os.environ["DUCTN_NODE_ID"] = "self-node"
        self.store = fleet_web.Store({
            "interval": "3", "hop_limit": "3", "peers": ["10.0.0.1:8787"],
            "discovery": "true", "discovery_port": "8790",
        })

    def tearDown(self):
        fleet_snapshot._STATIC.clear()
        os.environ.pop("DUCTN_NODE_ID", None)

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

    def test_seeds_gop_tinh_va_discovery(self):
        self.store.add_seed("10.0.0.9:8787")
        seeds = self.store._seeds()
        self.assertIn("10.0.0.1:8787", seeds)
        self.assertIn("10.0.0.9:8787", seeds)

    def test_gateway_seed_suy_tu_public_url(self):
        store = fleet_web.Store({
            "peers": [], "public_url": "https://fleet.diepxuan.io.vn",
            "gateway": "false",
        })
        self.assertEqual(store._gateway_seed(), "wss://fleet.diepxuan.io.vn/agent")

    def test_gateway_host_khong_tu_goi_vao_minh(self):
        store = fleet_web.Store({
            "peers": [], "public_url": "https://fleet.diepxuan.io.vn",
            "gateway": "true",
        })
        self.assertEqual(store._gateway_seed(), "")

    def test_gateway_url_dat_tay(self):
        store = fleet_web.Store({"peers": [], "gateway_url": "wss://g.example/agent"})
        self.assertEqual(store._gateway_seed(), "wss://g.example/agent")

    def test_gateway_url_khong_co_scheme(self):
        store = fleet_web.Store({"peers": [], "gateway_url": "fleet.diepxuan.io.vn"})
        self.assertEqual(store._gateway_seed(), "wss://fleet.diepxuan.io.vn/agent")

    def test_effective_listen_mo_ra_khi_co_discovery_va_token(self):
        self.assertEqual(
            fleet_web._effective_listen({"listen": "127.0.0.1", "token": "t", "discovery": "true"}),
            "0.0.0.0",
        )

    def test_effective_listen_giu_loopback_khi_chua_co_token(self):
        self.assertEqual(
            fleet_web._effective_listen({"listen": "127.0.0.1", "token": "", "discovery": "true"}),
            "127.0.0.1",
        )

    def test_effective_listen_tat_discovery(self):
        self.assertEqual(
            fleet_web._effective_listen({"listen": "127.0.0.1", "token": "t", "discovery": "false"}),
            "127.0.0.1",
        )


@unittest.skipUnless(HAS_WS, "cần websockets>=12")
class TestAgentDerivedToken(unittest.TestCase):
    def setUp(self):
        from utils import fleet_auth
        self.auth = fleet_auth
        self.secret = fleet_auth.generate_secret()

    def _headers(self, **kw):
        h = Headers()
        for k, v in kw.items():
            h[k.replace("_", "-")] = v
        return h

    def test_may_chi_co_totp_secret_van_nhan_agent_token_suy_ra(self):
        """Hai máy cùng totp_secret tự xác thực /agent được mà không cần chép agent_token."""
        cfg = {"token": "", "agent_token": "", "totp_secret": self.secret}
        derived = self.auth.peer_token(self.secret)
        self.assertTrue(
            fleet_web._authorized(cfg, "agent_token", "/agent", self._headers(Authorization="Bearer " + derived))
        )

    def test_token_suy_ra_khong_dung_cho_browser(self):
        cfg = {"token": "view", "agent_token": "agent", "totp_secret": self.secret}
        derived = self.auth.peer_token(self.secret)
        self.assertFalse(
            fleet_web._view_authorized(cfg, "/api/view?token=" + derived, self._headers())
        )

    def test_totp_secret_sai_thi_token_suy_ra_khac(self):
        other = self.auth.generate_secret()
        cfg = {"token": "", "agent_token": "", "totp_secret": other}
        derived = self.auth.peer_token(self.secret)
        self.assertFalse(
            fleet_web._authorized(cfg, "agent_token", "/agent", self._headers(Authorization="Bearer " + derived))
        )
