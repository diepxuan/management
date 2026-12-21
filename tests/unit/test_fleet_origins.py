#!/usr/bin/env python3
"""Tests for fleet_origins: học origin từ Host, state, gossip, bootstrap."""
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))

from utils import fleet_origins
from websockets.datastructures import Headers


class TestNormalize(unittest.TestCase):
    def test_normalize_host(self):
        self.assertEqual(fleet_origins.normalize_host("Fleet.Example.VN:443"), "fleet.example.vn")
        self.assertEqual(fleet_origins.normalize_host("10.0.0.5:8787"), "")
        self.assertEqual(fleet_origins.normalize_host("localhost:8787"), "")
        self.assertEqual(fleet_origins.normalize_host(""), "")
        self.assertEqual(fleet_origins.normalize_host("bad host"), "")

    def test_normalize_origin(self):
        self.assertEqual(
            fleet_origins.normalize_origin("https://Fleet.Example.VN/path?q=1"),
            "https://fleet.example.vn",
        )
        self.assertEqual(
            fleet_origins.normalize_origin("wss://fleet.example.vn/agent"),
            "https://fleet.example.vn",
        )
        self.assertEqual(fleet_origins.normalize_origin("fleet.example.vn"), "https://fleet.example.vn")
        self.assertEqual(fleet_origins.normalize_origin("ftp://x.vn"), "")

    def test_agent_url(self):
        self.assertEqual(
            fleet_origins.agent_url("https://fleet.example.vn"),
            "wss://fleet.example.vn/agent",
        )
        self.assertEqual(fleet_origins.agent_url(""), "")


class TestOriginFromRequest(unittest.TestCase):
    def _headers(self, **kw):
        h = Headers()
        for k, v in kw.items():
            h[k.replace("_", "-")] = v
        return h

    def test_loopback_co_host_la_origin(self):
        h = self._headers(Host="fleet.diepxuan.io.vn", X_Forwarded_Proto="https")
        self.assertEqual(
            fleet_origins.origin_from_request(h, "127.0.0.1"), "https://fleet.diepxuan.io.vn"
        )

    def test_ipv6_loopback_duoc_tin(self):
        h = self._headers(Host="fleet.diepxuan.io.vn")
        self.assertEqual(
            fleet_origins.origin_from_request(h, "::1"), "https://fleet.diepxuan.io.vn"
        )

    def test_request_tu_lan_khong_duoc_tin(self):
        h = self._headers(Host="fleet.evil.vn")
        self.assertEqual(fleet_origins.origin_from_request(h, "10.0.0.5"), "")

    def test_host_la_ip_bi_bo(self):
        h = self._headers(Host="10.0.0.5:8787")
        self.assertEqual(fleet_origins.origin_from_request(h, "127.0.0.1"), "")

    def test_header_khong_phan_biet_hoa_thuong(self):
        h = {"host": "fleet.example.vn"}
        self.assertEqual(
            fleet_origins.origin_from_request(h, "127.0.0.1"), "https://fleet.example.vn"
        )


class TestStore(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "origins.json")
        self.store = fleet_origins.OriginStore(self.path)

    def test_record_va_luu_file(self):
        self.assertTrue(self.store.record("https://fleet.example.vn", "node-a"))
        self.assertTrue(os.path.exists(self.path))
        again = fleet_origins.OriginStore(self.path)
        self.assertIn("https://fleet.example.vn", again.urls())

    def test_record_idempotent(self):
        now = time.time()
        self.assertTrue(self.store.record("https://fleet.example.vn", "node-a", now=now))
        self.assertFalse(self.store.record("https://fleet.example.vn", "node-a", now=now))

    def test_merge_tu_node_khac(self):
        self.assertTrue(
            self.store.merge([{"url": "https://g2.example.vn", "node_id": "n2", "ts": time.time()}])
        )
        self.assertIn("https://g2.example.vn", self.store.urls())

    def test_merge_bo_entry_het_han(self):
        self.assertFalse(
            self.store.merge([
                {"url": "https://old.example.vn", "node_id": "n2", "ts": time.time() - 10 ** 7}
            ])
        )

    def test_origin_hoc_duoc_uu_tien_truoc_bootstrap(self):
        self.store.record("https://other.example.vn", "n2", now=__import__("time").time())
        urls = self.store.urls()
        self.assertEqual(urls[0], "https://other.example.vn")
        self.assertIn("https://fleet.diepxuan.io.vn", urls)

    def test_urls_for_dial_bo_origin_cua_chinh_minh(self):
        self.store.record("https://self.example.vn", "self")
        self.assertNotIn("https://self.example.vn", self.store.urls_for_dial("self"))
        self.assertIn("https://self.example.vn", self.store.urls_for_dial("other"))

    def test_owners_of(self):
        self.store.record("https://shared.example.vn", "self")
        self.store.record("https://shared.example.vn", "other")
        self.assertEqual(self.store.owners_of("https://shared.example.vn"), {"self", "other"})
        self.assertEqual(self.store.owners_of("https://khac.example.vn"), set())

    def test_urls_for_dial_giu_origin_co_nhieu_owner(self):
        self.store.record("https://shared.example.vn", "self")
        self.store.record("https://shared.example.vn", "other")
        self.assertIn("https://shared.example.vn", self.store.urls_for_dial("self"))

    def test_file_hong_khong_lam_chet(self):
        with open(self.path, "w", encoding="utf-8") as f:
            f.write("khong-phai-json")
        store = fleet_origins.OriginStore(self.path)
        self.assertIn("https://fleet.diepxuan.io.vn", store.urls())
