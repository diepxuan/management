# Fleet dashboard

Web dashboard chỉ-đọc để xem trạng thái các host trong fleet từ một chỗ.
Đã có giai đoạn 1 (thu thập + hiển thị) và giai đoạn 2 (gossip giữa các
agent, chạy được qua nhiều mạng khác nhau).

## Nó làm gì

`ductnd` trên mỗi host tự đo chính nó (CPU, RAM, disk, ZFS, service, OS,
uptime) rồi phục vụ một trang web nhỏ. Mở trang ở một máy, khai báo các agent
còn lại, là thấy toàn bộ fleet.

Không cần database, không cần server trung tâm, không build frontend.

## Chạy thử

```bash
sudo ductn fleet:serve                 # bind 0.0.0.0:8787
ductn fleet:serve --port 9000          # chỉ đổi cổng để test
ductn fleet:snapshot --pretty          # dữ liệu thô của host hiện tại
```

Khi chạy như một phần của `ductnd` service, dashboard tự khởi động trong
thread riêng, **không tắt được bằng file cấu hình** — trạng thái luôn bật.

## Không còn file cấu hình

Từ 5.8.12 không còn `/etc/ductnd/fleet.conf`. Mọi thứ cố định trong code
(`fleet_snapshot.FLEET_CONFIG`, `fleet_auth.TOTP_SECRET`):

| Mục | Giá trị |
|---|---|
| Bind | `0.0.0.0:8787` |
| Discovery LAN | Luôn bật, UDP `8790`, broadcast + multicast `239.255.77.87` |
| Interval / hop | 3 giây / 3 hop |
| TLS verify | Bật |
| TOTP secret | `fleet_auth.TOTP_SECRET` dùng chung mọi bản cài |

Không còn `token`, `agent_token`, `peers`, `public_url`, `gateway`,
`gateway_url`, `discovery`, `discovery_port`. File cũ (nếu còn sót trên máy)
bị bỏ qua hoàn toàn và có thể xoá.

Biến môi trường chỉ dùng cho test/nhiều instance tạm:

| Biến | Ý nghĩa |
|---|---|
| `DUCTN_NODE_ID` | Ghi đè node id (khi clone VM trùng machine-id) |
| `DUCTN_FLEET_STATE_PATH` | Đổi file state origin (mặc định `/var/lib/ductnd/fleet-origins.json`) |
| `DUCTN_FLEET_CONF` | Không còn dùng để đọc cấu hình; giữ lại chỉ cho test cũ, bị bỏ qua |

## Mở dashboard

```bash
ductn fleet:url              # origin công khai đầu tiên (bootstrap nếu chưa học)
ductn fleet:url --all        # in mọi origin đã học, mỗi dòng một URL
xdg-open "$(ductn fleet:url)"
```

`fleet:url` đọc state origin đã học từ Host header của request đi qua
Cloudflare Tunnel, cộng origin bootstrap `https://fleet.diepxuan.io.vn`.
Chưa học được origin nào thì trả `http://127.0.0.1:8787`. Lệnh in đúng URL
ra stdout nên pipe được; **không còn token** trong URL.

### Đăng nhập OTP 6 số

Mở dashboard: nếu chưa có cookie session thì hiện form nhập mã 6 số
(Google Authenticator). Mã đúng đặt cookie `fleet_session`, ký HMAC stateless
suy từ secret chung — mọi replica xác thực được cookie của nhau, failover
qua nhiều host không cần session store.

```bash
ductn fleet:qr               # URI otpauth + QR ra terminal
```

Quét QR bằng Google Authenticator (hoặc thêm URI bằng tay). Secret cố định
trong code nên mọi máy in cùng một QR, quét một lần dùng cho mọi dashboard.

**Không còn `?token=...` hay `Authorization: Bearer` cho browser.** Chỉ OTP
hoặc cookie session. `/agent` dùng token gossip suy từ cùng secret, không cần
chép tay.

Lưu ý: repo/PPA public nên secret trong code là công khai; đây là lớp ngăn
truy cập tình cờ, lớp bảo vệ thật là Cloudflare Access đặt trước domain.

## API

Một cổng duy nhất phục vụ cả HTTP và WebSocket.

| Đường dẫn | Trả về |
|---|---|
| `GET /` | Trang dashboard (nhúng trong binary) |
| `GET /api/view` | JSON toàn bộ node đã biết |
| `GET /api/health` | `{"ok":true,"nodes":N,"clients":M}` |
| `GET /ws` | WebSocket, đẩy view mỗi chu kỳ |
| `GET /favicon.ico` | 204 |

Browser chỉ dùng cookie `fleet_session` lấy từ `/login?code=...` (OTP 6 số);
`/agent` chỉ nhận token gossip suy từ secret chung. Không còn token URL/Bearer,
không còn `agent_token` cấu hình tay.

## Gossip — nhiều mạng, có VPS cloud

Mỗi agent giữ kết nối **outbound** tới peer tìm thấy qua discovery LAN và
tới origin công khai đã học. Khi nhận snapshot mới hơn, nó lưu rồi forward
cho các kết nối khác (hop ≤ 3). Nhờ vậy agent nào cũng có view đủ của cả
fleet.

**Chỉ dùng outbound.** Máy sau NAT (LAN) vẫn tham gia được mà không cần mở
cổng: nó gọi ra VPS, và VPS trả lời ngược lại trên chính kết nối đó. Không
cần port forwarding, không cần VPN.

### Bố cục cho nhiều mạng

```
        Cloud VPS (có tên miền, sau Cloudflare Tunnel)
                 ▲          ▲
       gọi ra    │          │    gọi ra
        ┌────────┘          └────────┐
   ┌────┴─────┐                ┌─────┴────┐
   │ LAN A    │                │ LAN B    │
   │ 10.0.0.x │                │ 192.168  │
   └──────────┘                └──────────┘
```

Hai mạng khác nhau, không thấy nhau trực tiếp, nhưng cùng gọi VPS → thấy
nhau đủ. VPS đóng vai trò relay.

Discovery LAN **luôn bật**: agent phát beacon UDP broadcast + multicast cổng
8790 và tự mở kết nối tới peer mới. Không khai báo `peers` tay, không cấu
hình gì.

### Origin công khai tự học (nhiều domain)

Host nào nhận request qua Cloudflare Tunnel sẽ thấy `Host` là domain công
khai. Module `fleet_origins`:

- chỉ ghi nhận request **từ loopback** (cloudflared nối vào 127.0.0.1/::1),
  Host là tên miền hợp lệ; request trực tiếp từ LAN tới 0.0.0.0 bị bỏ qua để
  tránh máy LAN đầu độc danh sách;
- lưu state `/var/lib/ductnd/fleet-origins.json` (mode 600, atomic), entry
  `{url, node_id, ts}`, TTL 30 ngày;
- `https://<host>` được đổi thành seed `wss://<host>/agent`; node nào cũng
  dial các origin đã học, trừ origin chỉ do chính node mình phục vụ;
- danh sách origin lan qua gossip (message `origins`, forward theo hop); node
  chỉ nhận request thật mới ghi origin mới, còn lại chỉ gộp;
- bootstrap `https://fleet.diepxuan.io.vn` luôn có để node mới/máy ngoài LAN
  tìm được gateway đầu tiên; các domain khác tự học sau đó.

Failover nhiều domain/nhiều connector: cùng một origin có thể do nhiều node
quảng bá. Nếu seed trỏ về chính node này:

- origin **chỉ** do chính node này quảng bá → bỏ dial, xoá khỏi known_seeds
  (tránh vòng lặp log "trùng node_id" mỗi 5 giây);
- origin do node khác cũng quảng bá → vẫn thử lại để tới connector kia.
- seed LAN trỏ về chính mình → bỏ hẳn.

### Đồng bộ những gì

| Dữ liệu | Cách đồng bộ |
|---|---|
| Cấu hình/secret | Không cần — cùng build, cố định trong code |
| Snapshot node | Gossip hiện có |
| Origin công khai | Gossip message `origins` + state file |
| `node.id` | **Không** sync — phải khác nhau từng máy |

### Chống trùng kết nối

Nếu cả hai máy cùng gọi nhau sẽ có 2 kết nối. Quy ước: **bên có `node_id`
nhỏ hơn là bên gọi**. Hai bên tự tính, ra cùng kết quả, không cần thoả thuận.
Kết nối thừa bị đóng.

### Hội tụ và node chết

- Nối xong, mỗi bên gửi ngay toàn bộ trạng thái đang biết → hội tụ tức thì
- Mỗi chu kỳ gửi snapshot của chính mình cho peer
- Node im quá ~15s → `stale`, **không bị xoá khỏi bảng**
- Snapshot trùng `seq` chỉ forward một lần

### Điểm dễ sai đã sửa

**`seq` reset khi restart.** Nếu chỉ so `seq`, node vừa restart (seq về 1)
bị coi là cũ và đóng băng ở dữ liệu trước đó. Điều kiện đúng: chỉ từ chối
khi **cả** `seq` không lớn hơn **và** `ts` không mới hơn đáng kể.

**Không nhận diện được path trong handler.** `ServerConnection` của
`websockets` không lộ `request` ổn định giữa các phiên bản. Thay vì dựa vào
nội bộ thư viện, agent gửi frame `hello` đầu tiên; nhận được `hello` thì
chuyển sang chế độ agent. Token vẫn kiểm tra theo path ở `process_request`
nên quyền không bị nới.

**Chân trang.** Hiển thị gateway, số peer gossip và danh sách origin đã học
(`view.origins`), thay cho `peers_configured` cũ (nay cùng giá trị với
`origins` để tương thích ngược).

## Proxmox: VM và LXC

Khi agent chạy trên **node PVE bare metal**, nó gọi `pvesh` tại chỗ và lấy
toàn bộ khách của cluster:

```
pvesh get /cluster/resources --type vm
pvesh get /nodes
pvesh get /cluster/status
```

Kết quả nằm trong `pve` và `guests` của snapshot, rồi đi ra ngoài bằng
gossip như mọi dữ liệu khác. Trang hiện thêm bảng **VM / LXC trên Proxmox**:
VMID, tên, loại, node, trạng thái, CPU, RAM, disk, uptime.

### Vì sao không dùng API

`pvesh` chạy **tại chỗ** trên node, đọc thẳng `/etc/pve` và socket nội bộ.
Nó không mở cổng nào, không cần token, không cần gọi qua mạng. Với mạng bị
phân đoạn — node PVE không cho ai kết nối vào — đây là đường duy nhất, và
cũng là đường an toàn nhất.

Agent trên PVE không cần cấu hình gì: discovery LAN hoặc origin bootstrap sẽ
đưa nó tới hub. Nó đẩy snapshot ra hub, không cần mở firewall hay route từ
ngoài vào.

### Chi tiết đáng biết

**`pvesh` khởi tạo một tiến trình Perl mỗi lần gọi (~200-400ms).** Gọi ba
lệnh mỗi 3 giây sẽ làm chính node PVE chậm đi. Vì vậy riêng phần PVE có
cache **30 giây** (`_PVE_TTL`), trong khi số liệu host vẫn cập nhật mỗi 3
giây. Dữ liệu cluster đổi chậm nên 30 giây là đủ.

**Chỉ node PVE mới gọi `pvesh`.** `_pve_snapshot()` kiểm tra `_role()` trước;
máy thường trả `{}` và không chạy lệnh nào.

**Mọi node PVE báo cả cluster.** `pvesh get /cluster/resources` trả khách của
toàn cluster, không riêng node đang chạy. Nên nếu có nhiều node PVE cùng chạy
agent, bảng khách sẽ trùng — trang gộp theo `vmid` và lấy bản từ node có dữ
liệu tươi nhất.

**Chặn trần 400 khách** (`_PVE_MAX_GUESTS`) để một cluster lớn không làm
phình view gửi qua gossip.

**Giới hạn message phải lớn hơn dữ liệu, và chỗ này đã từng sai.** Bản đầu
đặt `max_size=64 KB`. Đo thực tế: 400 khách cho ra view **104 KB** và
snapshot gửi giữa hai agent là **92 KB**. Hub nhận `1009 message too big`
rồi cắt kết nối — node PVE biến mất khỏi bảng mà không có lỗi rõ ràng nào.
Nay là 2 MB (`MAX_MESSAGE`), có test chặn hồi quy.

**View không nhân bản khách.** Mỗi node PVE báo cả cluster, nên nếu giữ
`guests` trong từng node thì view phình gấp số node. `Store.view()` gom lên
top-level `guests`, gộp theo `vmid`, và mỗi node chỉ còn `guest_count`.

**Trạng thái hiển thị đúng:** `running`, `stopped`, và `template` (template
không phải "đã tắt"). Cả ba từng dễ bị gộp làm một.

**Clone VM làm trùng `node_id`.** Hai máy clone từ cùng một template dùng
chung `/etc/machine-id`, nên `_node_id()` trả về cùng một giá trị và hai
agent từ chối nhau như "kết nối trùng". Triệu chứng chỉ là "không thấy node
kia", rất khó đoán. Nay có cảnh báo rõ trong log, kèm gợi ý đặt
`DUCTN_NODE_ID` khác nhau trên mỗi máy.

### Kiểm chứng

Không có node PVE nào kết nối được từ máy phát triển (bị firewall chặn), nên
phần này test bằng hai cách:

- 10 unit test với `_run` giả: parse `nodes`, `guests`, `cluster`, dữ liệu
  rác, không có `pvesh`, host không phải PVE, cache không gọi lại, trần 400
- Dựng server với snapshot giả 5 khách (2 node, có template và máy stopped),
  render thật bằng trình duyệt headless: bảng hiện đủ 5 dòng, tiêu đề
  "VM / LXC trên Proxmox (5, 3 đang chạy)", không lỗi console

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
src/venv/bin/python tests/run.py unit    # 419 test, có 76 test cho fleet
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
| Gossip snapshot 400 khách | Hub nhận đủ, view 104 KB, node PVE hiện ra |
| Hub giới hạn 64 KB (bản cũ) | `1009 message too big`, node PVE mất hẳn |
| Gossip chuỗi A—B—C | A chỉ nối B nhưng trả về đủ 3 node |
| Kill B (trung gian) | A và C vẫn đủ 3 node, node mất liên lạc `stale` |
| 2 mạng khác nhau cùng gọi VPS | Cả hai thấy nhau qua VPS relay |
| Token gossip sai | Không kết nối được, chỉ thấy chính mình |
| Browser có token | 3/3 node, 1 kết nối, không lỗi |

## Giai đoạn tiếp theo

Giai đoạn 4: cài cloudflared trên máy hub, trỏ `fleet.diepxuan.io.vn` vào
`127.0.0.1:8787`, đặt Cloudflare Access trước đó.

Ký snapshot bằng Ed25519 (chống giả mạo node) nằm trong giai đoạn 4 — hiện
tại tin nhau qua token gossip suy từ secret dùng chung trong code.
