#!/usr/bin/env python3
"""Tests cho fleet_snapshot — thu thập dữ liệu host cho fleet dashboard."""
import os
import sys
import tempfile
import json
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))

from utils import fleet_snapshot


class Base(unittest.TestCase):
    def setUp(self):
        # _STATIC cache sống theo tiến trình — phải xoá giữa các test
        fleet_snapshot._STATIC.clear()

    def tearDown(self):
        fleet_snapshot._STATIC.clear()


class TestRole(Base):
    def test_container_la_lxc(self):
        with patch.object(fleet_snapshot, "_detect_virt", side_effect=lambda k: "lxc" if k == "container" else ""):
            self.assertEqual(fleet_snapshot._role(), "lxc")

    def test_vm_khi_khong_phai_container(self):
        with patch.object(fleet_snapshot, "_detect_virt", side_effect=lambda k: "kvm" if k == "vm" else ""):
            self.assertEqual(fleet_snapshot._role(), "vm")

    def test_pve_can_ca_pvesh(self):
        """Kernel -pve thôi chưa đủ; phải có pvesh mới là node PVE."""
        with patch.object(fleet_snapshot, "_detect_virt", return_value=""), \
             patch.object(fleet_snapshot._virt, "is_proxmox", return_value=True), \
             patch.object(fleet_snapshot, "_has_pvesh", return_value=True):
            self.assertEqual(fleet_snapshot._role(), "pve")

    def test_kernel_pve_nhung_thieu_pvesh_khong_phai_pve(self):
        """LXC trên host Proxmox thấy kernel -pve của host -> không được nhận là PVE."""
        with patch.object(fleet_snapshot, "_detect_virt", return_value=""), \
             patch.object(fleet_snapshot._virt, "is_proxmox", return_value=True), \
             patch.object(fleet_snapshot, "_has_pvesh", return_value=False):
            self.assertEqual(fleet_snapshot._role(), "vps")

    def test_container_thang_kernel_pve(self):
        """Container phải được nhận là lxc kể cả khi kernel là -pve."""
        with patch.object(fleet_snapshot, "_detect_virt", side_effect=lambda k: "lxc" if k == "container" else ""), \
             patch.object(fleet_snapshot._virt, "is_proxmox", return_value=True), \
             patch.object(fleet_snapshot, "_has_pvesh", return_value=True):
            self.assertEqual(fleet_snapshot._role(), "lxc")


class TestDetectVirt(Base):
    def _run_returns(self, code, out):
        return patch.object(
            fleet_snapshot.subprocess, "run",
            return_value=type("R", (), {"returncode": code, "stdout": out})(),
        )

    def test_none_khong_duoc_coi_la_virt(self):
        """systemd-detect-virt in "none" va tra ma 1 -> phai coi la rong."""
        with self._run_returns(1, "none\n"):
            self.assertEqual(fleet_snapshot._detect_virt("vm"), "")

    def test_lay_gia_tri_that(self):
        with self._run_returns(0, "lxc\n"):
            self.assertEqual(fleet_snapshot._detect_virt("container"), "lxc")

    def test_loi_lenh_tra_rong(self):
        with patch.object(fleet_snapshot.subprocess, "run", side_effect=OSError):
            self.assertEqual(fleet_snapshot._detect_virt("container"), "")


class TestNodeId(Base):
    def test_ghi_de_qua_env(self):
        with patch.dict(os.environ, {"DUCTN_NODE_ID": "node-test-1"}):
            self.assertEqual(fleet_snapshot._node_id(), "node-test-1")

    def test_sinh_va_luu_id(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "node.id")
            with patch.object(fleet_snapshot, "NODE_ID_PATH", path), \
                 patch.dict(os.environ, {"DUCTN_NODE_ID": ""}):
                first = fleet_snapshot._node_id()
                self.assertTrue(first)
                fleet_snapshot._STATIC.clear()
                self.assertEqual(fleet_snapshot._node_id(), first)
                self.assertTrue(os.path.exists(path))


class TestConfig(Base):
    def test_mac_dinh_bind_loopback_va_khong_token(self):
        with patch.dict(os.environ, {"DUCTN_FLEET_CONF": "/nonexistent/x.conf"}):
            cfg = fleet_snapshot.read_config()
        self.assertEqual(cfg["listen"], "127.0.0.1")
        self.assertEqual(cfg["token"], "")
        self.assertEqual(cfg["enabled"], "true")

    def test_doc_file_that(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "fleet.conf")
            with open(path, "w", encoding="utf-8") as f:
                f.write(
                    "[fleet]\nlisten = 0.0.0.0\nport = 9999\ntoken = abc\n"
                    "peers = 10.0.0.1:8787, 10.0.0.2:8787\ninterval = 5\n"
                )
            with patch.dict(os.environ, {"DUCTN_FLEET_CONF": path}):
                cfg = fleet_snapshot.read_config()
        self.assertEqual(cfg["listen"], "0.0.0.0")
        self.assertEqual(cfg["port"], "9999")
        self.assertEqual(cfg["token"], "abc")
        self.assertEqual(cfg["peers"], ["10.0.0.1:8787", "10.0.0.2:8787"])
        self.assertEqual(cfg["interval"], "5")

    def test_file_hong_khong_lam_chet(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "bad.conf")
            with open(path, "w", encoding="utf-8") as f:
                f.write("day khong phai ini [[[\n")
            with patch.dict(os.environ, {"DUCTN_FLEET_CONF": path}):
                cfg = fleet_snapshot.read_config()
        self.assertEqual(cfg["listen"], "127.0.0.1")


class TestCollect(Base):
    def test_du_cac_truong_bat_buoc(self):
        with patch.dict(os.environ, {"DUCTN_NODE_ID": "n1"}):
            snap = fleet_snapshot.collect()
        for key in (
            "node_id", "hostname", "fqdn", "ip", "role", "os", "virt",
            "seq", "ts", "uptime", "ductn_version", "services", "disk",
            "zfs", "net", "guests", "cpu", "mem",
        ):
            self.assertIn(key, snap, f"thiếu trường {key}")

    def test_json_serializable(self):
        import json

        with patch.dict(os.environ, {"DUCTN_NODE_ID": "n2"}):
            json.dumps(fleet_snapshot.collect())

    def test_seq_tang_dan(self):
        with patch.dict(os.environ, {"DUCTN_NODE_ID": "n3"}):
            a = fleet_snapshot.collect()
            b = fleet_snapshot.collect()
        self.assertGreater(b["seq"], a["seq"])

    def test_guests_rong_o_giai_doan_1(self):
        """Giai đoạn 1 chưa lấy guest; PVE điền ở giai đoạn 3."""
        with patch.dict(os.environ, {"DUCTN_NODE_ID": "n4"}):
            self.assertEqual(fleet_snapshot.collect()["guests"], [])


class TestMounts(Base):
    def test_khong_lap_cung_thiet_bi(self):
        """/ và /var cùng filesystem thì chỉ hiện một lần."""
        fake = type("U", (), {"used": 10, "total": 100, "percent": 10.0})()
        st = type("S", (), {"st_dev": 42})()

        with patch.object(fleet_snapshot.psutil, "disk_usage", return_value=fake), \
             patch.object(fleet_snapshot.os, "stat", return_value=st), \
             patch.object(fleet_snapshot, "_device_of", return_value="/dev/sda1"):
            mounts = fleet_snapshot._mounts()

        self.assertEqual(len(mounts), 1)
        self.assertEqual(mounts[0]["mount"], "/")

    def test_mount_khong_ton_tai_bi_bo_qua(self):
        with patch.object(fleet_snapshot.os, "stat", side_effect=OSError):
            self.assertEqual(fleet_snapshot._mounts(), [])


class TestZfs(Base):
    def test_khong_co_zpool_tra_rong(self):
        with patch.object(fleet_snapshot, "_run", return_value=None):
            self.assertEqual(fleet_snapshot._zfs(), [])

    def test_parse_zpool_list(self):
        out = "rpool\tONLINE\t1.81T\t200G\t1.61T\ntank\tDEGRADED\t2T\t1T\t1T"
        with patch.object(fleet_snapshot, "_run", return_value=out):
            pools = fleet_snapshot._zfs()
        self.assertEqual(len(pools), 2)
        self.assertEqual(pools[0]["name"], "rpool")
        self.assertEqual(pools[0]["state"], "ONLINE")
        self.assertEqual(pools[1]["state"], "DEGRADED")

    def test_dong_hong_bi_bo_qua(self):
        with patch.object(fleet_snapshot, "_run", return_value="chi-co-mot-cot"):
            self.assertEqual(fleet_snapshot._zfs(), [])


class TestLoopback(unittest.TestCase):
    def test_nhan_dien_loopback(self):
        for h in ("127.0.0.1", "::1", "localhost"):
            self.assertTrue(fleet_snapshot._is_loopback(h), h)

    def test_khong_phai_loopback(self):
        for h in ("0.0.0.0", "10.0.0.5", "::"):
            self.assertFalse(fleet_snapshot._is_loopback(h), h)


class TestPveCollect(unittest.TestCase):
    """Node PVE thu thập qua pvesh. Không có pvesh thật nên mock _run."""

    def setUp(self):
        fleet_snapshot._STATIC.clear()
        fleet_snapshot._STATIC["role"] = "pve"
        self.orig = fleet_snapshot._run

    def tearDown(self):
        fleet_snapshot._run = self.orig
        fleet_snapshot._STATIC.clear()

    def _mock(self, mapping):
        def fake(cmd, timeout=3):
            joined = " ".join(cmd)
            for key, value in mapping.items():
                if key in joined:
                    return value
            return None

        fleet_snapshot._run = fake

    def test_nodes_parse(self):
        self._mock({
            "/nodes": json.dumps([{
                "node": "pve1", "status": "online", "maxcpu": 24, "cpu": 0.184,
                "mem": 42949672960, "maxmem": 137438953472, "disk": 400000000000,
                "maxdisk": 900000000000, "uptime": 864000, "level": "",
            }])
        })
        nodes = fleet_snapshot._pve_nodes()
        self.assertEqual(len(nodes), 1)
        self.assertEqual(nodes[0]["name"], "pve1")
        self.assertEqual(nodes[0]["cpu_pct"], 18.4)
        self.assertEqual(nodes[0]["cores"], 24)

    def test_guests_parse_va_sap_xep(self):
        self._mock({
            "/cluster/resources": json.dumps([
                {"vmid": 200, "name": "z", "type": "qemu", "node": "pve3", "status": "running",
                 "maxmem": 1, "mem": 1, "cpu": 0.5},
                {"vmid": 100, "name": "a", "type": "lxc", "node": "pve1", "status": "running",
                 "maxmem": 1, "mem": 1, "cpu": 0.1},
            ])
        })
        guests = fleet_snapshot._pve_guests()
        self.assertEqual([g["vmid"] for g in guests], [100, 200])
        self.assertEqual(guests[0]["type"], "lxc")
        self.assertEqual(guests[1]["type"], "qemu")
        self.assertEqual(guests[0]["cpu_pct"], 10.0)

    def test_guest_khong_vmid_bi_bo(self):
        self._mock({"/cluster/resources": json.dumps([{"name": "x", "type": "lxc"}])})
        self.assertEqual(fleet_snapshot._pve_guests(), [])

    def test_pvesh_tra_rac_khong_raise(self):
        self._mock({"/nodes": "khong phai json"})
        self.assertEqual(fleet_snapshot._pve_nodes(), [])

    def test_pvesh_khong_co_thi_rong(self):
        self._mock({})
        self.assertEqual(fleet_snapshot._pve_nodes(), [])
        self.assertEqual(fleet_snapshot._pve_guests(), [])

    def test_cluster_status(self):
        self._mock({"/cluster/status": json.dumps([
            {"type": "cluster", "name": "diepxuan", "quorate": 1, "nodes": 3},
            {"type": "node", "name": "pve1"},
        ])})
        c = fleet_snapshot._pve_cluster()
        self.assertEqual(c["name"], "diepxuan")
        self.assertTrue(c["quorate"])
        self.assertEqual(c["nodes"], 3)

    def test_khong_quorate(self):
        self._mock({"/cluster/status": json.dumps([
            {"type": "cluster", "name": "x", "quorate": 0, "nodes": 2}])})
        self.assertFalse(fleet_snapshot._pve_cluster()["quorate"])

    def test_host_khong_phai_pve_thi_khong_goi_pvesh(self):
        fleet_snapshot._STATIC["role"] = "lxc"
        called = []
        fleet_snapshot._run = lambda cmd, timeout=3: called.append(cmd) or None
        self.assertEqual(fleet_snapshot._pve_snapshot(), {})
        self.assertEqual(called, [])

    def test_cache_khong_goi_lai_pvesh(self):
        calls = []

        def fake(cmd, timeout=3):
            calls.append(" ".join(cmd))
            return json.dumps([])

        fleet_snapshot._run = fake
        fleet_snapshot._pve_snapshot()
        first = len(calls)
        fleet_snapshot._pve_snapshot()
        self.assertEqual(len(calls), first, "lan goi thu hai phai dung cache")

    def test_gioi_han_so_guest(self):
        big = [{"vmid": i, "name": "g%d" % i, "type": "lxc", "node": "pve1", "status": "running"}
               for i in range(1, 500)]
        self._mock({"/cluster/resources": json.dumps(big)})
        self.assertEqual(len(fleet_snapshot._pve_guests()), fleet_snapshot._PVE_MAX_GUESTS)


if __name__ == "__main__":
    unittest.main()
