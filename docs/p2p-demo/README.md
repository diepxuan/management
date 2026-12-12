# P2P trong trình duyệt — HTML/JS

Demo đồng bộ P2P giữa các browser, không backend, không tài khoản.
Dữ liệu (state + file) đi **trực tiếp** giữa các peer qua WebRTC data channel.

Mở `index.html` bằng bất kỳ static server nào (không mở bằng `file://` —
ES module và WebSocket cần origin thật):

```bash
cd docs/p2p-demo
python3 -m http.server 8899
# rồi mở http://127.0.0.1:8899/
```

Để thấy P2P hoạt động, mở **hai cửa sổ**: một thường, một ẩn danh. Hai tab
cùng profile chia sẻ `userId` nên Trystero coi là cùng một người.

## Kết quả kiểm chứng

Chạy bằng Chromium headless, 3 browser context riêng, relay nội bộ:

```
t=2s peers A/B/C = 2/2/2
=== 3 PEER FULL MESH: true ===
state o 3 tab: ["alpha","alpha","alpha"]
tab 1 nhan dung: true (522 bytes)
tab 2 nhan dung: true (522 bytes)
```

Nghĩa là: 3 peer nối full mesh, state đồng bộ tới cả 3, file nhận đúng
từng byte. Không có gì đi qua server ngoài bước bắt tay.

## Thư viện

| | Trystero | WebTorrent |
|---|---|---|
| Phiên bản | `0.27.0` (11/11/2026) | `3.0.21` (27/07/2026) |
| License | MIT | MIT |
| Bundle (Brotli) | ~42–46 KB | ~62 KB (gzip) |
| Mô hình | room + action + state | torrent + magnet |
| Cần tracker | Không (6 chiến lược signaling) | Có (WebSocket tracker) |
| Browser ↔ desktop client | Không | Chỉ với client hỗ trợ WebRTC |

Chọn **Trystero** vì API gần với nhu cầu "đồng bộ giữa các client" hơn:
có sẵn state dùng chung, gửi file dạng chunk, progress, và đổi signaling
chỉ bằng một dòng import.

## Ba chiến lược signaling

Signaling chỉ là kênh phụ để hai browser trao đổi SDP. Sau khi nối,
không có dữ liệu ứng dụng nào đi qua nó.

| Chọn trong demo | Package | Cần dựng gì |
|---|---|---|
| `ws-relay` | `@trystero-p2p/ws-relay` | Relay WebSocket nhỏ (~1 file Node) |
| `torrent` | `@trystero-p2p/torrent` | Không — dùng tracker công khai |
| `nostr` | `trystero` | Không — dùng Nostr relay công khai |

**Lưu ý đã gặp thật:** trên máy này, toàn bộ tracker WebTorrent công khai
(`tracker.openwebtorrent.com`, `tracker.webtorrent.dev`, `open.ftorrent.com`)
resolve về `0.0.0.0` — bị chặn ở DNS nội bộ. Vì vậy chiến lược `torrent`
không nối được trong môi trường này, dù code đúng. Chiến lược `ws-relay`
với relay tự dựng thì chạy ngay.

Bài học: **đừng phụ thuộc relay công khai cho hệ thống nội bộ.** Dựng
`ws-relay` của mình là một file Node, kiểm soát được, và không bị chặn.

## Chạy relay riêng

```bash
npm i @trystero-p2p/ws-relay
node -e "
const { createWsRelayServer } = require('@trystero-p2p/ws-relay/server')
const s = createWsRelayServer({ port: 8898 })
s.ready.then(() => console.log('relay 8898'))
"
```

Rồi trong demo chọn signaling `ws-relay`, nhập `ws://<host>:8898`.
Production thì đặt sau TLS: `wss://relay.example.com`.

## API 0.27 — hai chỗ dễ sai

Bản 0.27 đổi API so với các ví dụ cũ trên mạng. Đã gặp và sửa:

**1. Cấu hình relay không phải `relayUrls`:**

```js
// SAI — "Cannot read properties of undefined (reading 'urls')"
joinRoom({ appId, relayUrls: ['ws://...'] }, room)

// ĐÚNG
joinRoom({ appId, relayConfig: { urls: ['ws://...'] } }, room)
```

**2. Callback nhận object, không phải string:**

```js
// SAI — "id.slice is not a function"
room.onPeerJoin((id) => ...)

// ĐÚNG — context là { peerId, userId, roles }
room.onPeerJoin(({ peerId, userId, roles }) => ...)
```

`onPeerLeave` cũng vậy: `{ peerId, userId }`.

`onReceive` của action phải **trả về boolean** để chấp nhận/từ chối, không
phải nhận dữ liệu:

```js
drop.onReceive((ctx) => ctx.byteLength <= 200 * 1024 ** 2)  // loc kich thuoc
drop.onMessage((bytes, ctx) => { /* du lieu that o day */ })
```

## Giới hạn thật của WebRTC — phải biết trước khi thiết kế

**Không có "không server" tuyệt đối.** Luôn cần:

1. **Signaling** — hai browser phải trao đổi SDP. Có thể là relay công khai
   (Nostr/MQTT/tracker) hoặc tự dựng. Không có cách nào bỏ hẳn bước này,
   trừ khi trao đổi SDP thủ công bằng copy-paste.
2. **STUN** — để biết IP công khai của mình. Các relay công khai thường
   kiêm luôn.
3. **TURN** — nếu một bên ở sau NAT đối xứng hoặc firewall chặn UDP. TURN
   **chuyển tiếp toàn bộ dữ liệu**, tức là mất tính P2P và tốn băng thông
   server. Tỷ lệ kết nối thất bại nếu không có TURN thường 10–20% trên
   mạng thật.

Nếu hai máy trong cùng LAN (như fleet của Sếp), WebRTC dùng host candidate
và nối trực tiếp, không cần STUN/TURN — đây là trường hợp dễ nhất.

**WebTorrent trong browser chỉ nói chuyện được với client hỗ trợ WebRTC.**
FAQ chính thức: *"a browser-based WebTorrent client can only connect to other
clients that support WebTorrent/WebRTC"*. Transmission, qBittorrent bản
thường **không** nối được với browser. Nếu cần browser ↔ daemon, phải dùng
`webtorrent-hybrid` ở phía daemon.

## Bảo mật

- Bắt tay được mã hoá AES-256-GCM; `password` phòng suy khoá bằng
  PBKDF2-SHA256 600 000 vòng
- `userId`/`peerId` sinh từ cặp khoá ECDSA P-256, đối chiếu với fingerprint
  chứng chỉ DTLS của WebRTC (RFC 8827) — chống giả mạo và chống relay đọc lén
- State có chữ ký + Hybrid Logical Clock, nên peer kiểm được ai ghi gì
- **Nhưng**: relay vẫn thấy metadata (hash topic phòng, thời điểm, IP).
  Dùng relay công khai nghĩa là để người khác thấy mẫu kết nối của mình.
  Với nội bộ, tự dựng relay.

## Khi nào nên và không nên

**Nên** khi: nhiều client cần chia sẻ dữ liệu trực tiếp, không muốn nuôi
backend, và chấp nhận được việc peer phải online cùng lúc để đồng bộ.

**Không nên** khi:
- Cần dữ liệu luôn sẵn kể cả khi mọi peer offline — WebRTC không có khái
  niệm lưu trữ; phải có peer giữ dữ liệu (`passive: true` trong Trystero
  chạy headless trên một máy nhỏ)
- Cần đồng bộ qua nhiều phiên, dữ liệu lớn, có xung đột phức tạp — lúc đó
  CRDT (Yjs) hoặc sync server hợp hơn
- Cần tin cậy tuyệt đối về thứ tự và tính duy nhất — P2P không có trọng tài

## File trong thư mục này

- `index.html` — toàn bộ demo, một file, không build step
- `screenshot-tabA.png` / `screenshot-tabB.png` — hai tab đã nối, state và
  file đã đồng bộ (chụp từ lần chạy test thật)
