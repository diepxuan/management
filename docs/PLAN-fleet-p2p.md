# Phương án: ductn Fleet — một trang web, thấy toàn bộ hạ tầng

Cập nhật sau khi Sếp xác nhận: **chỉ cần xem, không cần thao tác**; các máy
**chung LAN**; một số máy có **Cloudflare Tunnel** để xem từ ngoài.
Tên miền: **`fleet.diepxuan.io.vn`**.

Bổ sung sau: fleet trải trên **nhiều mạng khác nhau**, gồm cả **VPS cloud**.
Vì vậy giai đoạn 2 dùng **gossip** (không phải danh sách `peers` nối thẳng),
và chỉ dùng kết nối outbound để máy sau NAT vẫn tham gia được.

## Trạng thái

| GĐ | Nội dung | Trạng thái |
|---|---|---|
| 1 | Agent thu thập metrics + WS + trang tĩnh | **Xong** — xem `docs/FLEET-DASHBOARD.md` |
| 2 | Gossip + seed list, chạy nhiều mạng | **Xong** — đã test 2 mạng qua VPS relay |
| 3 | `pvesh` + cây cluster → node → VM/CT | **Xong** — `pvesh` tại chỗ, không dùng API |
| 4 | Gateway + cloudflared + Access | Chưa |
| 5 | Lịch sử 24h + cảnh báo | Chưa |

## 1. Điều Cloudflare Tunnel thay đổi

Ở phương án trước em phải lo WebRTC, STUN, TURN, xuyên NAT. **Không cần nữa.**

Cloudflare Tunnel tạo kết nối **outbound** từ trong LAN ra Cloudflare edge.
Browser ở đâu cũng vào được qua tên miền HTTPS. Không mở port, không cần IP
tĩnh, không cần VPN, không cần chứng chỉ tự quản.

Và quan trọng: **Cloudflare hỗ trợ WebSocket trên mọi gói, không cần cấu hình
thêm** ([tài liệu](https://developers.cloudflare.com/network/websockets/)).
Nghĩa là đường realtime chạy thẳng qua tunnel.

Hệ quả: toàn bộ phần khó của phương án cũ biến mất. Việc còn lại là thu thập
dữ liệu và hiển thị.

## 2. Kiến trúc

```
┌─ LAN 10.0.0.0/24 ─────────────────────────────────────┐
│                                                        │
│   [PVE node]  [PVE node]  [LXC 105]  [VPS]  [VM db]   │
│       │           │          │         │       │      │
│       └───────────┴──gossip──┴─────────┴───────┘      │
│                     (WebSocket, HTTP thường)           │
│                              │                         │
│                    agent nào cũng có view đủ            │
│                              │                         │
│                    ┌─────────┴─────────┐               │
│                    │ gateway (có       │               │
│                    │ cloudflared)      │               │
│                    │ 127.0.0.1:8787    │               │
│                    └─────────┬─────────┘               │
└──────────────────────────────┼─────────────────────────┘
                               │ outbound, không mở port
                    ┌──────────▼──────────┐
                    │  Cloudflare edge    │
                    │  fleet.<domain>     │
                    └──────────┬──────────┘
                               │ HTTPS + WSS
                    ┌──────────▼──────────┐
                    │ Browser ở bất kỳ đâu│
                    └─────────────────────┘
```

Ba lớp, mỗi lớp một việc:

| Lớp | Làm gì | Công nghệ |
|---|---|---|
| Thu thập | Mỗi host tự đo chính nó | `psutil` + `pvesh` |
| P2P LAN | Đồng bộ view giữa các agent | WebSocket + gossip |
| Ra ngoài | Đưa view ra internet | Cloudflare Tunnel |

**Điểm mấu chốt:** khi xem từ ngoài mạng, Sếp vẫn thấy **đủ toàn bộ**
VM/LXC/VPS/PVE, không chỉ máy gateway. Vì gateway đã có view đủ từ gossip
trong LAN. Đây chính là lý do phải có lớp P2P — nếu không, tunnel chỉ cho
thấy một máy.

## 3. Vì sao vẫn cần P2P trong LAN

Không phải để "cho có". Ba lý do thực:

1. **Xem từ ngoài phải thấy hết.** Gateway chỉ thấy mình nó nếu không có gossip.
2. **Không có điểm chết.** Máy nào cũng có view đủ, nên cloudflared đặt ở đâu
   cũng được. Máy đó hỏng thì chuyển tunnel sang máy khác, không mất dữ liệu.
3. **Không cần server trung tâm.** Không phải nuôi thêm một con VM chỉ để gom số.

Trong LAN thì WebSocket thường là đủ — không VPN, không WebRTC, không mã hoá
phức tạp. Đây là điểm khác căn bản so với phương án trước.

## 4. Mô hình dữ liệu

Mỗi agent gửi một snapshot JSON, mục tiêu dưới 8 KB:

```json
{
  "node_id": "ed25519:ab12…",
  "hostname": "postgresql", "fqdn": "postgresql.corp", "ip": "10.0.0.105",
  "role": "pve|vps|lxc|vm",
  "cluster": "pve-1", "pve_node": "pve-a",
  "gateway": true,
  "os": {"distro":"debian","codename":"trixie","release":"13","kernel":"7.0.14-24-pve"},
  "virt": "lxc",
  "ts": 1795278541.2, "seq": 88213,
  "cpu": {"cores":4,"pct":12.5,"load":[1.2,0.9,0.7]},
  "mem": {"used":1073741824,"total":4294967296},
  "disk": [{"mount":"/","used":100,"total":120}],
  "zfs": [{"pool":"rpool","state":"ONLINE","errors":0}],
  "net": {"ifaces":[{"name":"eth0","ip":"10.0.0.105","state":"up"}]},
  "guests": [],
  "services": [{"name":"ductnd","active":true},{"name":"postgresql","active":true}],
  "ductn_version": "5.8.7+debian~13"
}
```

`guests` chỉ có ở node PVE, lấy bằng **một lệnh** cho cả cluster:

```bash
pvesh get /cluster/resources --type vm --output-format json
```

Trả về toàn bộ VM/CT của cluster kèm `status`, `cpu`, `maxmem`, `disk`.
Nên chỉ **một** agent trong cluster được publish `guests` — chọn theo
`node_id` nhỏ nhất đang sống — để không có N bản trùng.

**Ràng buộc đã kiểm chứng:** máy 105 là LXC, **không có `pvesh`**, `/etc/pve`
không mount. Nên dữ liệu PVE chỉ lấy được từ agent chạy trên **node PVE bare
metal**. Nếu `ductnd` chưa cài ở đó, phải dùng PVE API + token chỉ-đọc
(cộng khoảng 1 ngày).

## 5. Gossip trong LAN

Đơn giản hơn phương án cũ nhiều vì không có NAT:

```
Seed list: /etc/ductnd/fleet.conf
  peers = 10.0.0.10, 10.0.0.11, 10.0.0.105

Mỗi 2s:   gửi snapshot của mình cho peer
Mỗi 30s:  gửi digest (node_id → seq), peer thiếu thì xin lại
Nhận snapshot: lưu nếu seq lớn hơn, forward nếu hop < 3
```

N ≤ 30 host: mỗi agent nối thẳng tới tất cả, đơn giản nhất, không cần gossip.
N > 30: mỗi agent nối 2–3 seed, gossip lan truyền.

Node im quá 30s → `stale`. Quá 5 phút → mờ, **không xoá** — để còn thấy
"máy này chết" thay vì nó biến mất khỏi bảng.

Chống giả mạo: mỗi agent có cặp khoá Ed25519 ở `/etc/ductnd/node.key`
(mode 600), `node_id` = hash khoá công khai, snapshot được ký. Không có khoá
thì không giả được máy khác. Dùng `cryptography` (đã phổ biến, PyInstaller
bundle được).

## Ghi chú triển khai 5.8.11

Discovery LAN (UDP broadcast + multicast) và gateway seed từ `public_url` đã
làm — xem `docs/FLEET-DASHBOARD.md`. Replica `fleet.diepxuan.io.vn` dùng cùng
`totp_secret` và cùng token; cookie/session stateless nên host nào nhận request
cũng xác thực được.

## 6. Gateway + Cloudflare Tunnel

Agent **chỉ bind `127.0.0.1:8787`**. Không mở port nào ra LAN hay internet.
cloudflared nối vào localhost.

`/etc/cloudflared/config.yml` trên máy gateway:

```yaml
tunnel: <UUID>
credentials-file: /etc/cloudflared/<UUID>.json
ingress:
  - hostname: fleet.diepxuan.com
    service: http://127.0.0.1:8787
  - service: http_status:404
```

Sếp **đã có** credential Cloudflare cho DNS ở `/etc/ductn/cloudflare`
(`ssl.py` dùng cho certbot dns-cloudflare). Có thể tận dụng để tự động hoá:

```bash
ductn fleet:expose fleet.diepxuan.com
```

lệnh này sẽ: tạo tunnel qua API, tạo bản ghi CNAME, cài systemd unit cho
cloudflared, và bật gateway trong `fleet.conf`. Không phải vào dashboard
Cloudflare làm tay.

**Dự phòng:** chạy cloudflared trên 2 máy cho cùng một tunnel. Cloudflare
phân phối request giữa các connector còn sống, nên một máy chết không mất
truy cập. Vì mọi agent đều có view đủ, bản sao nào nhận request cũng trả
lời đúng.

**Hai điều phải xử lý vì đi qua Cloudflare:**

- **Idle timeout.** Cloudflare đóng WebSocket nếu không có dữ liệu. Snapshot
  2–5s đã đủ, nhưng vẫn thêm ping 20s cho chắc.
- **Cloudflare khởi động lại edge** có thể cắt WebSocket. Trang web phải tự
  nối lại — prototype của em đã làm, backoff 2s.

## 7. Xác thực và bảo mật

Đây là phần **quan trọng nhất**, vì `ductn` chạy bằng **root** và có
`vm:command`, `ssh`, `zfs:*`. Đưa ra internet mà sai là mất máy.

**Bắt buộc, không thương lượng:**

1. **Read-only tuyệt đối.** Module web **không được import** bất cứ thứ gì từ
   tầng command. Endpoint chỉ đọc từ store trong RAM. Không có đường nào từ
   HTTP tới `subprocess`. Đây là ranh giới kiến trúc, không phải lời hứa.
2. **Cloudflare Access** đặt trước `fleet.diepxuan.com`. Miễn phí tới 50
   người dùng, có SSO/OTP. Kể cả khi lộ token vẫn không vào được.
3. **Token riêng** cho `/agent` (gossip) và `/view` (browser) — tách endpoint,
   tách token. Token `/agent` không bao giờ gửi ra browser.
4. **Bind localhost.** Agent không bind LAN trừ khi bật rõ trong config.
   Browser trong LAN dùng chế độ Direct thì mở riêng, có token.
5. **Giới hạn**: message ≤ 64 KB, rate limit 20 kết nối/phút/IP, timeout 30s
   cho client không gửi gì.
6. **Audit log** mọi kết nối `/agent` bị từ chối.

Không cần TLS tự quản: Cloudflare lo TLS ở edge, và đoạn cloudflared →
localhost không ra khỏi máy.

## 8. Giao diện

Một file `index.html` nhúng trong binary, agent serve ở `/`. Không build
step, không npm — giữ được việc cài bằng một file `.deb`.

- **Bảng tổng**: mỗi node một dòng — role, CPU, RAM, disk, uptime, guest, trạng thái, tuổi dữ liệu
- **Cây PVE**: cluster → node → VM/CT kèm trạng thái
- **Chi tiết node**: click vào xem đầy đủ, biểu đồ 60 giây
- **Cảnh báo**: mất liên lạc, RAM/disk > 90%, service chết, ZFS degraded
- Vẽ bằng SVG thuần, không thư viện chart — giữ trang dưới 100 KB

Cùng một trang dùng cho cả LAN và ngoài mạng; khác nhau chỉ ở URL.

## 9. Đã kiểm chứng bằng prototype

| Thử nghiệm | Kết quả |
|---|---|
| Browser nối trực tiếp 30 agent WebSocket | 30/30 realtime |
| Browser nối trực tiếp 110 agent | 107/110 realtime, ổn định |
| WebRTC 3 peer full mesh | Nối được, state và file đồng bộ đúng |
| Tracker WebTorrent công khai | **Bị chặn DNS nội bộ** → không dùng |
| Cloudflare WebSocket | Hỗ trợ mọi gói, không cần cấu hình |

Số đo cho thấy WebSocket dư sức cho quy mô này. WebRTC không cần cho đường
dữ liệu chính.

### Kiểm chứng câu hỏi "gateway trả về được toàn bộ không"

Dựng 3 agent theo topology **chuỗi** A—B—C, trong đó **A không hề nối trực
tiếp C** (A chỉ biết B). Hỏi A bằng một HTTP GET:

```
A (chi biet B): 3 node
  lxc-105    age=1.6s stale=False
  pve-a      age=1.6s stale=False
  vps-web    age=1.6s stale=False
```

A trả về **đủ 3 node** dù chỉ biết 1 peer trực tiếp — gossip forward qua
B. Đúng cơ chế sẽ dùng khi cloudflared gọi vào.

Sau đó **kill B** (node trung gian) và chờ 35 giây:

```
sau khi B chet 35s — A van tra ve 3 node:
  lxc-105    age= 36.2s stale=True
  pve-a      age=  0.0s stale=False
  vps-web    age= 36.2s stale=True
```

Node mất liên lạc **không biến mất** mà chuyển `stale=True`. A vẫn tự tươi.
Đây là hành vi mong muốn: thấy "máy này chết" thay vì nó lặng lẽ rời bảng.

Kích thước view: **1,4 KB cho 3 node** → 100 node khoảng 46 KB. Thoải mái
qua Cloudflare.

### Lỗi nhận diện PVE — đã sửa ở GĐ 1

`is_proxmox()` chỉ kiểm tra kernel có đuôi `-pve`. Một LXC nằm trên host
Proxmox **cũng thấy kernel đó**, nên bị nhận nhầm là node PVE. Máy
`openclaw` là ví dụ thật: `systemd-detect-virt` trả `lxc` nhưng code cũ cho
ra `pve`.

Cách đúng, đã áp dụng trong `fleet_snapshot._role()`: kiểm tra container/VM
**trước**, `pve` chỉ khi `is_proxmox() AND có pvesh`. Ngoài ra
`libsysinfo.check_vm()` trả chuỗi `"none"` (truthy) vì không xét returncode,
nên không dùng trực tiếp.

### Lỗi đã gặp trong prototype — phải nhớ khi làm thật

Agent **không lưu snapshot của chính mình** vào store. Khi còn peer thì nó
nhận lại bản của mình qua forward nên trông vẫn đúng; đến khi peer chết thì
nó tự đánh dấu mình là `stale` (age tăng dù vẫn đang chạy). Sửa bằng cách
`apply(snap, 0)` ngay khi sinh snapshot. Đây là lỗi chỉ lộ ra khi test mất
node — nếu chỉ test lúc mọi thứ bình thường sẽ không thấy.

## 10. Chia giai đoạn

| GĐ | Nội dung | Ước lượng | Xong thì được gì |
|---|---|---|---|
| **1** | Agent thu thập metrics + WS + trang tĩnh | 2 ngày | Mở web trong LAN thấy mọi host |
| **2** | Gossip LAN + seed list | 1,5 ngày | Agent nào cũng có view đủ |
| **3** | `pvesh` + cây cluster → node → VM/CT | 1,5 ngày | Thấy VM/LXC, đúng yêu cầu chính |
| **4** | Gateway + cloudflared + Access + hardening | 1,5 ngày | **Xem đủ từ ngoài mạng** |
| **5** | Lịch sử 24h + cảnh báo (tuỳ chọn) | 2 ngày | Xem lại quá khứ |

Tổng ~8,5 ngày. Giai đoạn 1 đã dùng được ngay trong LAN.

Mỗi giai đoạn một PR riêng, theo đúng quy tắc workspace.

## 11. Rủi ro và cách xử lý

| Rủi ro | Cách xử lý |
|---|---|
| Web UI thành lỗ hổng root | Read-only tách module, Access, token, bind localhost |
| Gateway chết thì mất truy cập | cloudflared trên 2 máy cùng tunnel; agent nào cũng có view đủ |
| `pvesh` chậm trên cluster lớn | Cache 10s, chỉ leader gọi, timeout 5s |
| Cloudflare cắt WebSocket | Heartbeat 20s, tự nối lại backoff 2s |
| RAM phình như bản 5.8.4 | Một asyncio loop riêng, không tạo Thread mỗi lần, giới hạn store |
| Tải CPU trên host yếu | Chu kỳ cấu hình được, mặc định 5s cho host dưới 2 core |
| Trùng guest giữa nhiều node PVE | Chỉ leader cluster publish `guests` |

## 12. Còn phải chốt

1. **[CHƯA]** `ductnd` đã cài trên node PVE bare metal chưa? Máy đang phát
   triển (`openclaw`, 10.0.0.122) là **LXC**: kernel `-pve` nhưng **không có
   `pvesh`, `/etc/pve` không mount**. Nếu mọi host đều là LXC thì GĐ 3 phải
   đi đường PVE API + token chỉ-đọc, cộng ~1 ngày.
2. **[XONG]** Tên miền: `fleet.diepxuan.io.vn`.
3. **[CHƯA]** Bao nhiêu host trong LAN? Dưới 30 thì bỏ được gossip, dùng
   `peers` nối thẳng như GĐ 1, tiết kiệm 1,5 ngày.

Hai điểm còn lại em tự quyết theo hướng an toàn: read-only tuyệt đối, và
Cloudflare Access đặt trước trang web.

Chốt xong ba điểm trên là em bắt tay GĐ 1.
