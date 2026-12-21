# UPDATE-2026-12-21 — Fleet không cấu hình, origin tự học (5.8.12)

## Mục đích

Sếp yêu cầu: không cần `/etc/ductnd/fleet.conf`; discovery và discovery_port
tự bật; `totp_secret` hardcode; TOTP thay cho `token`/`agent_token`; mọi thứ
tự động; `public_url` tự suy khi dùng nhiều domain khác nhau.

## Thay đổi

### Bỏ file cấu hình

`fleet_snapshot.read_config()` trả hằng số `FLEET_CONFIG`:

| Khoá | Giá trị |
|---|---|
| listen / port | `0.0.0.0` / `8787` |
| interval / hop_limit | `3` / `3` |
| tls_verify | `true` |
| discovery / discovery_port | `true` / `8790` |

`/etc/ductnd/fleet.conf` cũ bị bỏ qua hoàn toàn, có thể xoá. Không còn
`enabled`, `token`, `agent_token`, `peers`, `public_url`, `gateway`,
`gateway_url`.

### TOTP-only

- Secret: `fleet_auth.TOTP_SECRET` (base32, cố định trong code).
- Browser: `/` không cookie → form OTP → `/login?code=` đặt cookie
  `fleet_session` (HMAC-SHA256, TTL 12h). Bỏ `?token=`/Bearer trên view.
- Agent: `/agent` kiểm token `fleet_auth.agent_token()` = HMAC(secret,
  `fleet-agent-v1`), gửi qua `Authorization: Bearer`; cookie browser không
  mở được `/agent`.
- CLI: `fleet:qr` in `otpauth://` + QR; `fleet:totp:init` đã bỏ.
- `fleet:url` in URL trần, `--all` in mọi origin.

### Origin tự học (nhiều domain)

Module `fleet_origins.py`:

- `origin_from_request(headers, remote)`: chỉ nhận khi remote là loopback
  (`127.0.0.0/8`, `::1`, `::ffff:127.x`) và `Host` là hostname hợp lệ (bỏ
  IP, localhost, port). Scheme từ `X-Forwarded-Proto`, mặc định `https`.
- `OriginStore`: state JSON `/var/lib/ductnd/fleet-origins.json` (mode 600,
  ghi atomic), entry `{url, node_id, ts}`, TTL 30 ngày, tối đa 256 entry.
- Gossip message `type: "origins"` (hop ≤ 3, forward tiếp, gộp theo
  `(url, node_id)` lấy `ts` lớn hơn); gửi cho peer mới ngay khi hello.
- Seed: `wss://<host>/agent` cho mọi origin trừ origin chỉ do chính node
  phục vụ; nếu nhiều node cùng owner (failover connector) vẫn dial.
- Bootstrap: `https://fleet.diepxuan.io.vn` luôn có trong danh sách để node
  mới/máy ngoài LAN tìm được gateway; domain khác tự học từ request thật.
- `Store.record_origin()` được gọi trong `process_request` cho mọi request.
- `view.origins` / `view.peers_configured` trả danh sách origin.

### Khác

- Bind luôn `0.0.0.0` (`_effective_listen`), bỏ guard token.
- `service._start_fleet_web` không còn tắt theo `enabled`.
- Trang bỏ `sessionStorage` token, hiển thị origin thay vì `peers_configured`.
- Discovery chạy không điều kiện.

## Bảo mật

Repo và PPA **public**, secret trong code là công khai. OTP/cookie/token chỉ
ngăn truy cập tình cờ. Cloudflare Access (Sếp sẽ bật) là lớp bảo vệ thật;
Access kiểm JWT trước khi request tới origin.

## Validation

- `PYTHONPATH=src python3 -m unittest tests.unit.test_fleet_web tests.unit.test_fleet_auth tests.unit.test_fleet_discovery tests.unit.test_fleet_snapshot tests.unit.test_fleet_origins` — 137 test
- Toàn bộ suite: 485 test OK
- Cần test thật: deploy 5.8.12 lên openclaw + dev, xoá `fleet.conf`, xem log
  học origin, browser OTP, nhiều domain.

## Troubleshooting

- Không thấy node LAN: kiểm UDP 8790 + hostname; xem `seeds` và `origins`
  trong `/api/view` (cần cookie).
- `fleet:url` ra bootstrap dù đã vào domain khác: request phải đi qua
  cloudflared (loopback) tới origin; kiểm log `fleet: học origin`.
- OTP sai: đồng hồ lệch > 30s → `ductn time:sync`.
- Muốn thêm domain mới: cấu hình route Cloudflare Tunnel → mở dashboard qua
  domain đó một lần, origin tự học và lan qua gossip.
