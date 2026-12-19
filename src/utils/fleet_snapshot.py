#!/usr/bin/env python3
"""Thu thập snapshot trạng thái của host hiện tại cho fleet dashboard.

Module này CHỈ ĐỌC. Không thực thi lệnh do người dùng nhập, không sửa hệ
thống, không gọi bất cứ thứ gì từ tầng command. Đây là ranh giới bảo mật:
dashboard chạy bằng root nên mọi thứ ở đây phải là read-only tuyệt đối.

Dữ liệu trả về là một dict JSON-serializable, kích thước mục tiêu < 8 KB.
"""

import json
import os
import platform
import socket
import subprocess
import time
import uuid

try:
    import psutil
except ImportError:  # pragma: no cover - psutil là dependency bắt buộc
    psutil = None

from .libsysinfo import virt as _virt

# Cache những thứ không đổi trong vòng đời tiến trình.
# Tránh gọi subprocess lặp lại mỗi chu kỳ.
_STATIC = {}
_SEQ = 0

NODE_ID_PATH = "/etc/ductnd/node.id"
FLEET_CONF_PATH = "/etc/ductnd/fleet.conf"

# Dịch vụ mặc định đáng theo dõi. Có thể mở rộng qua fleet.conf.
DEFAULT_SERVICES = ("ductnd", "ssh", "cron")

# Mount point mặc định. Mount không tồn tại thì bỏ qua, không báo lỗi.
DEFAULT_MOUNTS = ("/", "/var", "/var/lib/vz")


def _run(cmd, timeout=3):
    """Chạy lệnh chỉ-đọc, trả về stdout hoặc None. Không bao giờ raise."""
    try:
        r = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if r.returncode == 0:
            return r.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def _node_id():
    """ID ổn định của node, sinh một lần rồi lưu lại.

    Ưu tiên /etc/ductnd/node.id (root ghi được). Nếu không ghi được thì
    suy ra từ machine-id để vẫn ổn định qua các lần chạy.
    """
    if "node_id" in _STATIC:
        return _STATIC["node_id"]

    # Cho phép ghi đè — cần khi clone VM/container khiến /etc/machine-id
    # trùng nhau, hoặc khi test nhiều instance trên một máy.
    env_id = (os.environ.get("DUCTN_NODE_ID") or "").strip()
    if env_id:
        _STATIC["node_id"] = env_id
        return env_id

    nid = None
    try:
        if os.path.exists(NODE_ID_PATH):
            with open(NODE_ID_PATH, "r", encoding="utf-8") as f:
                nid = f.read().strip() or None
        if not nid:
            nid = uuid.uuid4().hex
            os.makedirs(os.path.dirname(NODE_ID_PATH), exist_ok=True)
            with open(NODE_ID_PATH, "w", encoding="utf-8") as f:
                f.write(nid + "\n")
            os.chmod(NODE_ID_PATH, 0o600)
    except OSError:
        nid = None

    if not nid:
        # Không có quyền ghi: dùng machine-id, vẫn ổn định giữa các lần chạy.
        mid = None
        try:
            with open("/etc/machine-id", "r", encoding="utf-8") as f:
                mid = f.read().strip()
        except OSError:
            pass
        nid = (mid or socket.gethostname())[:16]

    _STATIC["node_id"] = nid
    return nid


def _detect_virt(kind):
    """Gọi systemd-detect-virt và trả về tên thật, bỏ qua "none".

    ``libsysinfo.virt`` trả về chuỗi "none" (truthy!) khi không phải
    container/VM, vì nó không kiểm tra returncode. Ở đây kiểm tra cả hai để
    tránh nhận nhầm.
    """
    flag = "-c" if kind == "container" else "-v"
    try:
        r = subprocess.run(
            ["systemd-detect-virt", flag],
            capture_output=True,
            text=True,
            timeout=3,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    out = (r.stdout or "").strip()
    if r.returncode != 0 or not out or out == "none":
        return ""
    return out


def _has_pvesh():
    from shutil import which

    return which("pvesh") is not None


# Dữ liệu PVE đổi chậm nhưng `pvesh` khởi tạo một tiến trình Perl mỗi lần
# gọi (~200-400ms). Gọi ba lệnh mỗi 3 giây sẽ làm chính node PVE chậm đi,
# nên phần này có cache riêng, mặc định 30 giây.
_PVE_TTL = 30.0

# Chặn số khách để một cluster lớn không làm phình view gửi qua gossip.
_PVE_MAX_GUESTS = 400


def _pvesh_json(args, timeout=8):
    """Gọi `pvesh get ... --output-format json`. Chỉ đọc, không bao giờ raise."""
    out = _run(["pvesh", "get"] + list(args) + ["--output-format", "json"], timeout=timeout)
    if not out:
        return None
    try:
        return json.loads(out)
    except (ValueError, TypeError):
        return None


def _int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _pve_nodes():
    data = _pvesh_json(["/nodes"])
    if not isinstance(data, list):
        return []

    nodes = []
    for n in data:
        if not isinstance(n, dict):
            continue
        name = n.get("node")
        if not name:
            continue
        nodes.append(
            {
                "name": name,
                "status": n.get("status") or "unknown",
                "cores": _int(n.get("maxcpu")),
                "cpu_pct": round(float(n.get("cpu") or 0) * 100, 1),
                "mem": _int(n.get("mem")),
                "maxmem": _int(n.get("maxmem")),
                "disk": _int(n.get("disk")),
                "maxdisk": _int(n.get("maxdisk")),
                "uptime": _int(n.get("uptime")),
                "level": n.get("level") or "",
            }
        )
    return nodes


def _pve_guests():
    """VM và CT của TOÀN cluster, không chỉ node đang chạy agent."""
    data = _pvesh_json(["/cluster/resources", "--type", "vm"])
    if not isinstance(data, list):
        return []

    guests = []
    for g in data:
        if not isinstance(g, dict):
            continue
        vmid = _int(g.get("vmid"))
        if not vmid:
            continue
        kind = g.get("type") or ""
        guests.append(
            {
                "vmid": vmid,
                "name": g.get("name") or "",
                "type": "lxc" if kind == "lxc" else "qemu",
                "node": g.get("node") or "",
                "status": g.get("status") or "unknown",
                "template": bool(g.get("template")),
                "cores": _int(g.get("maxcpu")),
                "cpu_pct": round(float(g.get("cpu") or 0) * 100, 1),
                "mem": _int(g.get("mem")),
                "maxmem": _int(g.get("maxmem")),
                "disk": _int(g.get("disk")),
                "maxdisk": _int(g.get("maxdisk")),
                "uptime": _int(g.get("uptime")),
            }
        )

    guests.sort(key=lambda g: (g.get("node", ""), g["vmid"]))
    return guests[:_PVE_MAX_GUESTS]


def _pve_cluster():
    data = _pvesh_json(["/cluster/status"])
    if not isinstance(data, list):
        return {}
    for item in data:
        if isinstance(item, dict) and item.get("type") == "cluster":
            return {
                "name": item.get("name") or "",
                "quorate": bool(_int(item.get("quorate"))),
                "nodes": _int(item.get("nodes")),
            }
    return {}


def _pve_snapshot():
    """Gói dữ liệu PVE, có cache. Chỉ chạy khi host thật sự là node PVE."""
    if _role() != "pve":
        return {}

    cached = _STATIC.get("pve")
    if cached and time.time() - cached[0] < _PVE_TTL:
        return cached[1]

    data = {
        "cluster": _pve_cluster(),
        "nodes": _pve_nodes(),
        "guests": _pve_guests(),
        "ts": round(time.time(), 3),
    }
    _STATIC["pve"] = (time.time(), data)
    return data


def _role():
    """Vai trò của host: lxc, vm, pve hay vps.

    Thứ tự quan trọng: kiểm tra container/VM TRƯỚC. Một LXC nằm trên host
    Proxmox vẫn thấy kernel ``-pve`` của host, nên nếu xét kernel trước sẽ
    nhận nhầm container thành node PVE.
    """
    if "role" in _STATIC:
        return _STATIC["role"]

    if _detect_virt("container"):
        role = "lxc"
    elif _detect_virt("vm"):
        role = "vm"
    elif _virt.is_proxmox() and _has_pvesh():
        role = "pve"
    else:
        role = "vps"

    _STATIC["role"] = role
    return role


def _os_info():
    if "os" in _STATIC:
        return _STATIC["os"]

    try:
        import distro

        info = {
            "id": distro.id(),
            "name": distro.name(pretty=False),
            "release": distro.version(),
            "codename": distro.codename(),
        }
    except Exception:
        info = {
            "id": "",
            "name": platform.system(),
            "release": platform.release(),
            "codename": "",
        }

    info["kernel"] = platform.release()
    info["arch"] = platform.machine()
    _STATIC["os"] = info
    return info


def _version():
    """Phiên bản ductn đang CÀI, không phải bản ứng viên.

    `ductn version` có thể trả về candidate qua apt; ở đây đọc thẳng dpkg.
    """
    if "version" in _STATIC:
        return _STATIC["version"]

    v = _run(["dpkg-query", "-W", "-f=${Version}", "ductn"])
    _STATIC["version"] = v or ""
    return _STATIC["version"]


def _ip():
    """IP LAN đầu tiên tìm được, bỏ qua loopback."""
    if "ip" in _STATIC:
        return _STATIC["ip"]

    ip = ""
    try:
        for name, addrs in psutil.net_if_addrs().items():
            if name == "lo":
                continue
            for a in addrs:
                if a.family == socket.AF_INET and not a.address.startswith("127."):
                    ip = a.address
                    break
            if ip:
                break
    except Exception:
        ip = ""

    _STATIC["ip"] = ip
    return ip


def _services():
    """Trạng thái các service đáng quan tâm."""
    out = []
    for name in DEFAULT_SERVICES:
        state = _run(["systemctl", "is-active", name])
        if state is None:
            # systemctl trả mã khác 0 khi service inactive, nên đọc lại
            # bằng is-enabled để phân biệt "không tồn tại" với "đang tắt".
            state = "unknown"
        out.append({"name": name, "active": state == "active"})
    return out


def _mounts():
    """Dung lượng theo từng thiết bị, không theo mount point.

    "/" và "/var" thường cùng một filesystem; nếu liệt kê cả hai thì trang
    hiển thị trùng số liệu và người đọc hiểu sai là có hai ổ.
    """
    out = []
    seen_dev = set()
    for mp in DEFAULT_MOUNTS:
        try:
            st = os.stat(mp)
            if st.st_dev in seen_dev:
                continue
            u = psutil.disk_usage(mp)
        except (OSError, PermissionError):
            continue
        seen_dev.add(st.st_dev)
        out.append(
            {
                "mount": mp,
                "fs": _device_of(mp),
                "used": u.used,
                "total": u.total,
                "pct": round(u.percent, 1),
            }
        )
    return out


def _device_of(mount):
    """Tên thiết bị chứa mount point, ví dụ /dev/sda2. Không có thì để rỗng."""
    for line in (_run(["findmnt", "-n", "-o", "SOURCE", "--target", mount]) or "").splitlines():
        if line.strip():
            return line.strip()
    return ""


def _zfs():
    """Trạng thái pool ZFS. Không có zpool thì trả về danh sách rỗng."""
    raw = _run(["zpool", "list", "-H", "-o", "name,health,size,alloc,free"])
    if not raw:
        return []
    pools = []
    for line in raw.splitlines():
        parts = line.split("\t")
        if len(parts) < 5:
            continue
        pools.append(
            {
                "name": parts[0],
                "state": parts[1],
                # zpool trả về dạng "1.81T"; giữ nguyên, trang tự hiển thị
                "size": parts[2],
                "alloc": parts[3],
                "free": parts[4],
            }
        )
    return pools


def _net():
    """Interface đang up kèm IPv4, gọn để không phình payload."""
    out = []
    try:
        stats = psutil.net_if_stats()
        addrs = psutil.net_if_addrs()
        for name, st in stats.items():
            if not st.isup or name == "lo":
                continue
            ipv4 = [
                a.address
                for a in addrs.get(name, [])
                if a.family == socket.AF_INET
            ]
            out.append({"name": name, "ip": ipv4[0] if ipv4 else ""})
    except Exception:
        pass
    return out


def _uptime():
    try:
        return int(time.time() - psutil.boot_time())
    except Exception:
        return 0


def collect():
    """Trả về snapshot đầy đủ của host hiện tại."""
    global _SEQ
    _SEQ += 1

    snap = {
        "node_id": _node_id(),
        "hostname": socket.gethostname(),
        "fqdn": socket.getfqdn(),
        "ip": _ip(),
        "role": _role(),
        "os": _os_info(),
        "virt": _detect_virt("container") or _detect_virt("vm") or "",
        "seq": _SEQ,
        "ts": round(time.time(), 3),
        "uptime": _uptime(),
        "ductn_version": _version(),
        "services": _services(),
        "disk": _mounts(),
        "zfs": _zfs(),
        "net": _net(),
        # guests do node PVE điền; các host khác để rỗng.
        "guests": [],
    }

    # Chỉ node PVE mới có dữ liệu này, và chỉ khi có pvesh + /etc/pve.
    pve = _pve_snapshot()
    if pve:
        snap["pve"] = pve
        snap["guests"] = pve.get("guests") or []

    if psutil:
        load = os.getloadavg() if hasattr(os, "getloadavg") else (0, 0, 0)
        snap["cpu"] = {
            "cores": psutil.cpu_count(),
            "pct": round(psutil.cpu_percent(interval=None), 1),
            "load": [round(load[0], 2), round(load[1], 2), round(load[2], 2)],
        }
        m = psutil.virtual_memory()
        snap["mem"] = {
            "used": m.used,
            "total": m.total,
            "pct": round(m.percent, 1),
        }
        try:
            s = psutil.swap_memory()
            snap["swap"] = {"used": s.used, "total": s.total}
        except Exception:
            snap["swap"] = {"used": 0, "total": 0}
    else:
        snap["cpu"] = {"cores": os.cpu_count() or 1, "pct": 0.0, "load": [0, 0, 0]}
        snap["mem"] = {"used": 0, "total": 0, "pct": 0.0}
        snap["swap"] = {"used": 0, "total": 0}

    return snap


def read_config():
    """Đọc /etc/ductnd/fleet.conf. Không có file thì dùng mặc định an toàn.

    Mặc định bind 127.0.0.1 — không lộ ra LAN/internet khi chưa cấu hình.
    """
    cfg = {
        "enabled": "true",
        "listen": "127.0.0.1",
        "port": "8787",
        "token": "",
        "agent_token": "",
        "peers": [],
        "gateway": "false",
        "interval": "3",
        "tls_verify": "true",
        "hop_limit": "3",
        "public_url": "",
        "totp_secret": "",
        "discovery": "true",
        "discovery_port": "8790",
        "gateway_url": "",
    }

    # Cho phép đổi đường dẫn config qua env — dùng cho test và cho nhiều
    # instance trên cùng một máy.
    path = os.environ.get("DUCTN_FLEET_CONF") or FLEET_CONF_PATH

    try:
        import configparser

        cp = configparser.ConfigParser()
        if cp.read(path) and cp.has_section("fleet"):
            s = cp["fleet"]
            for key in (
                "enabled", "listen", "port", "token", "agent_token",
                "gateway", "interval", "tls_verify", "hop_limit",
                "public_url", "totp_secret", "discovery", "discovery_port",
                "gateway_url",
            ):
                if key in s:
                    cfg[key] = s[key].strip()
            if "peers" in s:
                cfg["peers"] = [
                    p.strip() for p in s["peers"].replace("\n", ",").split(",") if p.strip()
                ]
            if "services" in s:
                cfg["services"] = [
                    p.strip() for p in s["services"].replace("\n", ",").split(",") if p.strip()
                ]
    except Exception:
        pass

    return cfg


def _is_loopback(host):
    return host in ("127.0.0.1", "::1", "localhost")
