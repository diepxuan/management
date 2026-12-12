# Fleet dashboard — Giai đoạn 1

Web dashboard chỉ-đọc để xem trạng thái các host trong fleet từ một chỗ.
Giai đoạn 1 làm phần thu thập và hiển thị; đồng bộ P2P giữa các agent là
giai đoạn 2.

## Nó làm gì

`ductnd` trên mỗi host tự đo chính nó (CPU, RAM, disk, ZFS, service, OS,
uptime) rồi phục vụ một trang web nhỏ. Mở trang ở một máy, khai báo các agent
còn lại, là thấy toàn bộ fleet.

Không cần database, không cần server trung tâm, không build frontend.

## Chạy thử

```bash
sudo ductn fleet:serve                 # http://127.0.0.1:8787
ductn fleet:serve --port 9000 --listen 0.0.0.0   # cần token, xem bên dưới
ductn fleet:snapshot --pretty          # dữ liệu thô của host hiện tại
```

Khi chạy như một phần của `ductnd` service, dashboard tự khởi động trong
thread riêng. Tắt bằng `enabled = false` trong config.

## Cấu hình

`/etc/ductnd/fleet.conf`:

```ini
[fleet]
enabled  = true                 ; false để tắt hẳn
listen   = 127.0.0.1            ; mặc định chỉ loopback
port     = 8787
token    =                       ; bắt buộc nếu listen khác loopback
interval = 3                     ; giây giữa hai lần đo
peers    = 10.0.0.10:8787, 10.0.0.11:8787
```

`peers` là danh sách agent khác. Trang web đọc danh sách này từ `/api/view`
rồi tự mở WebSocket tới từng agent — đó là cách "thấy mọi host" ở giai đoạn 1
mà chưa cần gossip.

Không có file config thì mọi thứ vẫn chạy với mặc định an toàn.

Biến môi trường dùng cho test và cho nhiều instance trên một máy:

| Biến | Ý nghĩa |
|---|---|
| `DUCTN_FLEET_CONF` | Đổi đường dẫn file config |
| `DUCTN_NODE_ID` | Ghi đè node id (cần khi clone VM trùng machine-id) |

## API

Một cổng duy nhất phục vụ cả HTTP và WebSocket.

| Đường dẫn | Trả về |
|---|---|
| `GET /` | Trang dashboard (nhúng trong binary) |
| `GET /api/view` | JSON toàn bộ node đã biết |
| `GET /api/health` | `{"ok":true,"nodes":N,"clients":M}` |
| `GET /ws` | WebSocket, đẩy view mỗi chu kỳ |
| `GET /favicon.ico` | 204 |

Token (nếu đặt) nhận qua `?token=...` hoặc header `Authorization: Bearer ...`.

## Bảo mật

Đây là phần quan trọng nhất, vì `ductn` chạy bằng root.

**Ranh giới kiến trúc:** `fleet_web.py` không import bất cứ thứ gì từ tầng
command (`registry`, `system`, `vm`, ...). Nó chỉ đọc dict đã thu thập sẵn.
Không có đường nào từ HTTP tới `subprocess`.

Các biện pháp đang có:

1. **Bind `127.0.0.1` mặc định.** Không lộ ra LAN khi chưa cấu hình.
2. **Từ chối bind ra ngoài khi chưa có token.** `run()` raise `RuntimeError`
   thay vì lặng lẽ mở cổng. Đã có test.
3. **Token** kiểm tra trước mọi route, kể cả WebSocket.
4. **Message tối đa 64 KB**, `ping_interval=20` để phát hiện kết nối chết.
5. **`Cache-Control: no-store`**, `X-Content-Type-Options: nosniff`.
6. Trang web tự chứa, không gọi CDN — chạy được trong LAN kín.

Khi đưa ra internet, đặt Cloudflare Access trước tên miền; xem
[PLAN-fleet-p2p.md](PLAN-fleet-p2p.md).

## Quyết định thiết kế

**Một cổng cho cả HTTP và WebSocket.** Dùng hook `process_request` của
`websockets`, request thường trả HTML/JSON, request nâng cấp thành WebSocket.
Không cần `aiohttp`, không cần hai cổng, cloudflared chỉ cần trỏ vào một
địa chỉ.

**`websockets>=12` thay vì bản Debian.** Debian trixie chỉ có 10.4, thiếu
`websockets.asyncio.server`. Bản pip được PyInstaller nhúng vào binary nên
bản hệ thống không ảnh hưởng. Đã kiểm chứng bằng build onefile thật.

**Trang nhúng qua `--add-data`.** HTML nằm ở `src/utils/fleet_page.html`,
đóng gói vào `_MEIPASS/utils`. `_page_html()` tìm cả hai vị trí nên chạy được
từ source lẫn từ binary.

**Thread riêng, không đụng scheduler.** Service hiện tại là thread-based,
thêm một asyncio loop trong thread riêng là ít xâm lấn nhất. Dashboard là
phụ: nếu cổng bận hoặc lỗi, daemon vẫn chạy.

## Lỗi đã gặp khi làm — đừng lặp lại

**1. Nhận sai LXC thành node PVE.** `is_proxmox()` chỉ xem kernel có đuôi
`-pve`. Một LXC nằm trên host Proxmox vẫn thấy kernel của host, nên bị nhận
là `pve`. Sửa: kiểm tra container/VM **trước**, và `pve` chỉ khi có `pvesh`.

**2. `libsysinfo.check_vm()` trả về chuỗi `"none"`.** Hàm không kiểm tra
returncode, mà `systemd-detect-virt -v` in `none` và trả mã 1. `"none"` là
chuỗi truthy nên `check_vm() or check_container()` luôn chọn `"none"`.
`fleet_snapshot._detect_virt()` kiểm tra cả returncode và lọc `"none"`.
Không sửa `libsysinfo` để tránh đổi hành vi `vm:info`.

**3. `/` và `/var` cùng filesystem.** Liệt kê theo mount point thì hiện hai
dòng trùng số liệu, người đọc tưởng có hai ổ. Sửa: gộp theo `st_dev`.

## Kiểm chứng

```bash
src/venv/bin/python tests/run.py unit    # 384 test, có 41 test cho fleet
```

Đã chạy thật:

| Kiểm tra | Kết quả |
|---|---|
| `GET /` trên binary đóng gói | 200, 11 273 bytes |
| 2 agent, `peers` trỏ nhau | Trang hiện 2/2 node, 2/2 kết nối |
| Token sai / thiếu | 401 |
| Token đúng (query và Bearer) | 200 |
| Bind `0.0.0.0` không token | Bị từ chối, có thông báo rõ |
| PyInstaller onefile | Build OK, trang nhúng, websockets bundle |

## Giai đoạn tiếp theo

Giai đoạn 2 thay `peers` bằng gossip: mỗi agent đẩy snapshot cho peer, node
nhận forward tiếp (hop ≤ 3), nên **một** agent là đủ để thấy cả fleet và
cloudflared chỉ cần trỏ vào nó. Cấu trúc `Store.nodes` đã sẵn cho việc này.
