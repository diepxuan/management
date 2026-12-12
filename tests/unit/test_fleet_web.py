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
        self.assertTrue(fleet_web._authorized(self._cfg(""), "/api/view", self._headers()))

    def test_co_token_thi_bat_buoc(self):
        cfg = self._cfg("abc")
        self.assertFalse(fleet_web._authorized(cfg, "/api/view", self._headers()))
        self.assertFalse(fleet_web._authorized(cfg, "/api/view?token=sai", self._headers()))

    def test_token_dung_trong_query(self):
        cfg = self._cfg("abc")
        self.assertTrue(fleet_web._authorized(cfg, "/api/view?token=abc", self._headers()))

    def test_token_dung_trong_bearer(self):
        cfg = self._cfg("abc")
        self.assertTrue(
            fleet_web._authorized(cfg, "/api/view", self._headers(Authorization="Bearer abc"))
        )

    def test_token_rong_khong_khop(self):
        cfg = self._cfg("abc")
        self.assertFalse(fleet_web._authorized(cfg, "/api/view?token=", self._headers()))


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


if __name__ == "__main__":
    unittest.main()
