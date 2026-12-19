# UPDATE-2026-12-19 — Fleet OTP login, QR enrollment, discovery LAN (5.8.11)

## Mục đích

Cho dashboard fleet (`fleet.diepxuan.io.vn`) hai nhu cầu Sếp nêu:

1. Mở **có** `?token=...` thì vào thẳng; mở **không có** token thì hiện form
   nhập mã 6 số (OTP, Google Authenticator) thay vì `401` JSON.
2. Các agent tự nối với nhau khi bật `ductnd` — discovery LAN + tự gọi gateway
   công khai — không cần khai báo `peers` tay.
3. CLI có lệnh in QR để thêm fleet vào Google Authenticator.

## Cấu hình

`/etc/ductnd/fleet.conf`, thêm:

```ini
totp_secret = <base32 32 ký tự>   ; sinh bằng `ductn fleet:totp:init`
discovery   = true                 ; mặc định true
discovery_port = 8790
gateway_url =                      ; mặc định suy từ public_url
```

Mọi host trong fleet nên dùng **chung** `totp_secret`:
- cookie `fleet_session` kiểm stateless → replica nào nhận request cũng xác
  thực được (failover không cần session store),
- token gossip suy từ `totp_secret` nên `/agent` tự xác thực được mà không
  phải chép `agent_token` bằng tay.

## Lệnh mới

```bash
sudo ductn fleet:totp:init   # sinh totp_secret (giữ khoá khác), in QR
ductn fleet:qr               # URI otpauth + QR ra terminal
ductn fleet:url              # vẫn in URL kèm token, pipe được
```

## Luồng đăng nhập

- `GET /` có `?token=` hoặc `Authorization: Bearer` → vào thẳng.
- `GET /` có cookie `fleet_session` hợp lệ → vào thẳng.
- Ngược lại → trang nhập mã 6 số (`/login`); mã đúng → `Set-Cookie:
  fleet_session=v1.<exp>.<hmac>; HttpOnly; SameSite=Lax`.
- Cookie sai/hết hạn → về form OTP. `/api/view` không auth → 401 JSON.
- `/agent` vẫn chỉ nhận `agent_token` (hoặc token suy từ `totp_secret`),
  **không** nhận cookie browser.

## Discovery và gateway

- `fleet_discovery.py`: phát/nghe UDP beacon ở cổng 8790 trên
  `255.255.255.255`, broadcast từng interface và multicast `239.255.77.87`.
  Thấy peer mới → `add_seed("ip:port")` → `Store.dial`.
- Beacon chỉ chứa `node_id`, `port`, `protocol` (không token, không dữ liệu host).
- Agent có `public_url` và không phải `gateway = true` tự thêm seed
  `wss://<public_url>/agent`; `gateway_url` ghi đè. Host gateway không tự
  gọi vào tunnel của chính nó.
- Khi `discovery = true` và đã có token, dashboard bind `0.0.0.0` (thay vì
  loopback) để máy khác LAN gọi vào được; chưa có token thì giữ loopback.
  Bất kỳ bind nào ngoài loopback vẫn bị `run()` từ chối nếu thiếu token.

## Dependencies

- `segno>=1.5` (QR terminal); marker `python_version >= "3.8"` như websockets.
  Không có segno thì `fleet:qr` vẫn in URI otpauth, chỉ không vẽ QR.

## File liên quan

- `src/utils/fleet_auth.py` (mới): TOTP, cookie session, otpauth URI, token gossip suy từ secret
- `src/utils/fleet_discovery.py` (mới): beacon UDP broadcast + multicast
- `src/utils/fleet_web.py`: login OTP, cookie, discovery, gateway seed, bind tự động
- `src/utils/fleet_snapshot.py`: khoá cấu hình mới
- `src/utils/fleet_serve.py`: `fleet:qr`, `fleet:totp:init`
- `src/requirements.txt`: `segno`
- `src/utils/__init__.py`: import hai module mới
- `tests/unit/test_fleet_auth.py`, `test_fleet_discovery.py`, `test_fleet_web.py`, `test_modules.py`

## Validation

- `PYTHONPATH=src python3 -m unittest tests.unit.test_fleet_auth tests.unit.test_fleet_discovery tests.unit.test_fleet_web`
- `python3 -m py_compile` các file đổi
- `python3 tests/check_naming.py`
- Đã build thử binary PyInstaller? chưa — CI `Build` + PPA là bước kiểm chứng.

## Troubleshooting

- OTP luôn sai: đồng hồ máy lệch > 30s → `ductn time:sync`. Mã được chấp nhận
  trong ±1 chu kỳ (teo lệch ~30s).
- Browser vẫn 401 / không vào: kiểm cookie `fleet_session` có trong trình duyệt
  không (mở sau khi đăng nhập, đảm bảo cùng domain `fleet.diepxuan.io.vn`).
- Hai host không thấy nhau: kiểm beacon UDP 8790 không bị firewall/LXC mạng
  cách ly, và `totp_secret` giống nhau trên cả hai; xem `seeds` trong `/api/view`.
- `fleet:qr` không có QR: thiếu `segno` → dùng URI otpauth in kèm để thêm tay.
