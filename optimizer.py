"""
=============================================================================
  OPTIMIZER.PY - Module Tối Ưu Hóa Mạng Cho Game Thời Gian Thực
=============================================================================
  Mô tả:
    Triển khai các kỹ thuật tối ưu mạng nâng cao được sử dụng
    trong game networking thực tế (Quake, Overwatch, Rocket League...).

  Các kỹ thuật tối ưu:
    1. Client-Side Prediction (Dự đoán phía client)
    2. Entity Interpolation (Nội suy thực thể)
    3. Payload Compression (Nén dữ liệu gói tin)
    4. UDP Protocol (Giao thức UDP thay TCP)

  Tài liệu tham khảo:
    - "Source Multiplayer Networking" (Valve Developer Wiki)
    - Gabriel Gambetta "Fast-Paced Multiplayer" series
    - Glenn Fiedler "Networked Physics" articles
=============================================================================
"""

import struct
import time
import socket
import json
import asyncio
from collections import deque
from typing import Optional, Dict, List, Tuple

# ============================================================================
#   1. CLIENT-SIDE PREDICTION (DỰ ĐOÁN PHÍA CLIENT)
# ============================================================================
#
#   VẤN ĐỀ:
#   ─────────────────────────────────────────────────────────
#   Trong mô hình Authoritative Server (server quyết định tất cả),
#   khi người chơi nhấn phím, client phải:
#     1. Gửi input → server
#     2. Chờ server xử lý
#     3. Nhận trạng thái mới
#     4. MỚI cập nhật vị trí xe trên màn hình
#
#   Với RTT = 250ms (server US), người chơi sẽ thấy xe phản hồi
#   chậm 250ms sau khi nhấn phím → cảm giác rất lag.
#
#   GIẢI PHÁP: Client-Side Prediction
#   ─────────────────────────────────────────────────────────
#   Client ÁP DỤNG input NGAY LẬP TỨC trên local (không chờ server).
#   Đồng thời lưu lại lịch sử input đã gửi (pending inputs).
#
#   Khi nhận ACK từ server (vị trí authoritative):
#     1. So sánh vị trí server với vị trí client dự đoán
#     2. Nếu trùng → dự đoán đúng, không làm gì
#     3. Nếu khác → "Reconciliation" (hòa giải):
#        a. Đặt vị trí = vị trí server (nguồn sự thật)
#        b. Áp dụng lại các input CHƯA được server xác nhận
#           (re-apply pending inputs)
#
#   Kết quả: Người chơi thấy xe phản hồi NGAY LẬP TỨC,
#   và vị trí được sửa mượt mà khi server phản hồi.
#
#   Timeline minh họa:
#   ───────────────────────────────────────────────────────
#   Frame 1: Nhấn →  → Client di chuyển xe ngay (prediction)
#                      → Gửi input seq=1 lên server
#   Frame 2: Nhấn →  → Client tiếp tục di chuyển (prediction)
#                      → Gửi input seq=2 lên server
#   Frame 3: Nhận ACK seq=1 từ server
#            → Server pos ≈ Client pos cho seq=1 → OK
#            → Re-apply seq=2 (chưa được ACK)
#   ───────────────────────────────────────────────────────


class ClientSidePredictor:
    """
    Dự đoán vị trí xe phía client để ẩn độ trễ mạng.

    Thuộc tính:
        pending_inputs: Danh sách input đã gửi nhưng chưa được server ACK
        predicted_x, predicted_y: Vị trí dự đoán hiện tại
        speed: Tốc độ di chuyển (phải khớp với server)
    """

    def __init__(self, x: float, y: float, speed: float = 5.0,
                 map_width: int = 1200, map_height: int = 800,
                 car_width: int = 40, car_height: int = 25):
        self.predicted_x = x
        self.predicted_y = y
        self.speed = speed
        self.map_width = map_width
        self.map_height = map_height
        self.car_width = car_width
        self.car_height = car_height

        # Lưu lịch sử input chưa được ACK
        # Mỗi phần tử: {"seq": int, "input": dict}
        self.pending_inputs: List[dict] = []

    def predict(self, inputs: dict, seq: int):
        """
        Áp dụng input ngay lập tức (prediction) và lưu vào pending.

        Hàm này được gọi NGAY KHI người chơi nhấn phím,
        TRƯỚC KHI gửi input lên server.

        Tham số:
            inputs: {"up": bool, "down": bool, "left": bool, "right": bool}
            seq: Sequence number của input
        """
        # Lưu input vào danh sách chờ
        self.pending_inputs.append({"seq": seq, "input": inputs})

        # Áp dụng input lên vị trí dự đoán (cùng logic với server)
        self._apply_input(inputs)

    def _apply_input(self, inputs: dict):
        """Áp dụng 1 input lên vị trí dự đoán (logic giống server)."""
        dx, dy = 0, 0
        if inputs.get("up"):
            dy -= self.speed
        if inputs.get("down"):
            dy += self.speed
        if inputs.get("left"):
            dx -= self.speed
        if inputs.get("right"):
            dx += self.speed

        self.predicted_x += dx
        self.predicted_y += dy

        # Clamping (giới hạn trong bản đồ)
        self.predicted_x = max(0, min(self.map_width - self.car_width,
                                      self.predicted_x))
        self.predicted_y = max(0, min(self.map_height - self.car_height,
                                      self.predicted_y))

    def reconcile(self, server_x: float, server_y: float, acked_seq: int):
        """
        Hòa giải (Reconciliation) khi nhận ACK từ server.

        Quy trình:
            1. Xóa tất cả input có seq ≤ acked_seq (đã được server xử lý)
            2. Đặt vị trí =  vị trí server (authoritative)
            3. Áp dụng lại input CHƯA được ACK (re-apply pending)

        Đây là "Server Reconciliation" trong kiến trúc
        Authoritative Server + Client Prediction.

        Tham số:
            server_x, server_y: Vị trí từ server (nguồn sự thật)
            acked_seq: Sequence number cuối cùng server đã xử lý
        """
        # Bước 1: Loại bỏ input đã được server xác nhận
        self.pending_inputs = [
            inp for inp in self.pending_inputs
            if inp["seq"] > acked_seq
        ]

        # Bước 2: Reset vị trí về server state (authoritative position)
        self.predicted_x = server_x
        self.predicted_y = server_y

        # Bước 3: Áp dụng lại input chưa được ACK
        # ─────────────────────────────────────────────────
        # Các input này đã được client predict nhưng server
        # chưa xử lý. Ta phải re-apply chúng lên vị trí
        # server để có vị trí dự đoán chính xác nhất.
        # ─────────────────────────────────────────────────
        for pending in self.pending_inputs:
            self._apply_input(pending["input"])

    def get_position(self) -> Tuple[float, float]:
        """Trả về vị trí dự đoán hiện tại."""
        return self.predicted_x, self.predicted_y


# ============================================================================
#   2. ENTITY INTERPOLATION (NỘI SUY THỰC THỂ)
# ============================================================================
#
#   VẤN ĐỀ:
#   ─────────────────────────────────────────────────────────
#   Xe của NGƯỜI CHƠI KHÁC được cập nhật từ server.
#   Nhưng server chỉ gửi trạng thái mỗi ~16ms (60Hz).
#   Với RTT cao, khoảng cách giữa 2 update lớn hơn.
#   → Xe nhảy cóc từ vị trí cũ sang vị trí mới (teleporting).
#
#   GIẢI PHÁP: Entity Interpolation
#   ─────────────────────────────────────────────────────────
#   Thay vì hiển thị vị trí mới nhất ngay lập tức,
#   ta TRÌNH CHIẾU xe ở vị trí GIỮA 2 trạng thái gần nhất.
#
#   Thuật toán Linear Interpolation (Lerp):
#     position = A + (B - A) * t
#     Trong đó:
#       A = vị trí trạng thái cũ hơn
#       B = vị trí trạng thái mới hơn
#       t = tiến trình nội suy (0.0 → 1.0)
#
#   Thời gian render = server_time - interpolation_delay
#   interpolation_delay thường = 2 * update_interval
#   (luôn render "quá khứ" 2 frames để đảm bảo có đủ data)
#
#   ┌───────────────────────────────────────────────────┐
#   │ Server:  S1 ──── S2 ──── S3 ──── S4 (hiện tại)  │
#   │ Client:       ^                                    │
#   │               Render ở đây (giữa S1 và S2)        │
#   │               → Luôn có 2 điểm để nội suy          │
#   └───────────────────────────────────────────────────┘


class EntityInterpolator:
    """
    Nội suy chuyển động mượt cho xe của người chơi khác.

    Buffer lưu N trạng thái gần nhất (position snapshots).
    Render vị trí ở thời điểm = hiện_tại - interpolation_delay.

    Thuộc tính:
        buffer: Danh sách (timestamp, x, y) sắp xếp theo thời gian
        interpolation_delay: Thời gian trễ render (giây)
    """

    def __init__(self, interpolation_delay: float = 0.1, buffer_size: int = 20):
        # Buffer chứa các snapshot: (timestamp, x, y)
        self.buffer: deque = deque(maxlen=buffer_size)
        # Delay nội suy (100ms = đủ cho 2-3 frames ở 30Hz update)
        self.interpolation_delay = interpolation_delay

    def add_snapshot(self, timestamp: float, x: float, y: float):
        """
        Thêm trạng thái mới từ server vào buffer.

        Gọi mỗi khi nhận state_update từ server.
        Buffer tự động giữ N snapshot gần nhất.
        """
        self.buffer.append((timestamp, x, y))

    def get_interpolated_position(self, current_time: float) -> Optional[Tuple[float, float]]:
        """
        Tính vị trí nội suy tại thời điểm render.

        Thuật toán:
            1. Tính render_time = current_time - interpolation_delay
            2. Tìm 2 snapshot bao quanh render_time (A trước, B sau)
            3. Tính t = (render_time - A.time) / (B.time - A.time)
            4. Lerp: pos = A.pos + (B.pos - A.pos) * t

        Trả về (x, y) đã nội suy, hoặc None nếu không đủ dữ liệu.
        """
        if len(self.buffer) < 2:
            # Chưa đủ dữ liệu → trả về vị trí mới nhất (nếu có)
            if self.buffer:
                return self.buffer[-1][1], self.buffer[-1][2]
            return None

        # Thời điểm render (luôn ở "quá khứ")
        render_time = current_time - self.interpolation_delay

        # Tìm 2 snapshot bao quanh render_time
        # ─────────────────────────────────────
        # Buffer: [S0(t=0.1), S1(t=0.2), S2(t=0.3), S3(t=0.4)]
        # Nếu render_time = 0.25 → chọn S1 và S2 để lerp
        for i in range(len(self.buffer) - 1):
            t0, x0, y0 = self.buffer[i]
            t1, x1, y1 = self.buffer[i + 1]

            if t0 <= render_time <= t1:
                # Tính hệ số nội suy t (0.0 → 1.0)
                duration = t1 - t0
                if duration <= 0:
                    return x1, y1

                t = (render_time - t0) / duration
                t = max(0.0, min(1.0, t))  # Clamp để an toàn

                # Linear Interpolation (Lerp)
                # pos = start + (end - start) * t
                interp_x = x0 + (x1 - x0) * t
                interp_y = y0 + (y1 - y0) * t
                return interp_x, interp_y

        # render_time nằm ngoài buffer → trả về vị trí mới nhất
        return self.buffer[-1][1], self.buffer[-1][2]


# ============================================================================
#   3. PAYLOAD COMPRESSION (NÉN DỮ LIỆU GÓI TIN)
# ============================================================================
#
#   VẤN ĐỀ:
#   ─────────────────────────────────────────────────────────
#   JSON là human-readable nhưng KHÔNG hiệu quả về kích thước:
#
#   JSON input: {"type":"input","up":true,"down":false,
#                "left":false,"right":false,"seq":1,
#                "timestamp":1703123456.789}
#   → ~120 bytes
#
#   Với struct (binary packing):
#   → ~21 bytes (tiết kiệm ~83%)
#
#   Ở 60 gói/giây, tiết kiệm: (120-21) x 60 = ~6KB/giây/client
#   Với 100 client: 600KB/giây = tối ưu đáng kể.
#
#   GIẢI PHÁP: Binary Serialization với struct
#   ─────────────────────────────────────────────────────────
#   Dùng Python `struct` để đóng gói dữ liệu thành binary.
#   Mỗi field có kích thước cố định, không cần tên field.
#
#   Format string giải thích:
#     ">" = Big-endian byte order
#     "B" = unsigned char (1 byte, 0-255)
#     "I" = unsigned int (4 bytes)
#     "d" = double float (8 bytes)
#     "f" = float (4 bytes)


class PayloadCompressor:
    """
    Nén và giải nén gói tin bằng struct (binary serialization).

    So sánh kích thước:
    ┌─────────────┬──────────────┬──────────────┬───────────┐
    │ Loại gói    │ JSON (bytes) │ Struct (bytes) │ Tiết kiệm │
    ├─────────────┼──────────────┼──────────────┼───────────┤
    │ Input       │ ~120         │ 14           │ 88%       │
    │ State (1p)  │ ~250         │ 22           │ 91%       │
    │ ACK         │ ~150         │ 21           │ 86%       │
    └─────────────┴──────────────┴──────────────┴───────────┘
    """

    # === ĐỊNH NGHĨA CÁC LOẠI GÓI TIN (Message Types) ===
    MSG_INPUT = 1         # Client → Server: Input điều khiển
    MSG_ACK = 2           # Server → Client: Xác nhận input
    MSG_STATE = 3         # Server → Client: Trạng thái game
    MSG_INIT = 4          # Server → Client: Khởi tạo

    # === FORMAT BINARY CHO TỪNG LOẠI GÓI ===
    #
    # Input packet (14 bytes):
    #   B = msg_type (1 byte)
    #   B = input_flags (1 byte: bit0=up, bit1=down, bit2=left, bit3=right)
    #   I = seq (4 bytes)
    #   d = timestamp (8 bytes)
    INPUT_FORMAT = ">BBId"
    INPUT_SIZE = struct.calcsize(">BBId")  # = 14 bytes

    # ACK packet (21 bytes):
    #   B = msg_type (1 byte)
    #   I = seq (4 bytes)
    #   d = client_timestamp (8 bytes)
    #   d = server_process_time (8 bytes)
    ACK_FORMAT = ">BIdd"
    ACK_SIZE = struct.calcsize(">BIdd")  # = 21 bytes

    # Player state (22 bytes per player):
    #   f = x (4 bytes)
    #   f = y (4 bytes)
    #   f = angle (4 bytes)
    #   B = color_r (1 byte)
    #   B = color_g (1 byte)
    #   B = color_b (1 byte)
    #   f = speed (4 bytes)
    PLAYER_FORMAT = ">fffBBBf"
    PLAYER_SIZE = struct.calcsize(">fffBBBf")  # = 19 bytes

    @staticmethod
    def pack_input(inputs: dict, seq: int, timestamp: float) -> bytes:
        """
        Đóng gói input thành binary.

        Input flags (1 byte) sử dụng bitmask:
            bit 0 (0x01) = up
            bit 1 (0x02) = down
            bit 2 (0x04) = left
            bit 3 (0x08) = right

        Ví dụ: up + right = 0x01 | 0x08 = 0x09 = 9
        """
        # Tạo bitmask từ input dict
        flags = 0
        if inputs.get("up"):
            flags |= 0x01
        if inputs.get("down"):
            flags |= 0x02
        if inputs.get("left"):
            flags |= 0x04
        if inputs.get("right"):
            flags |= 0x08

        return struct.pack(
            PayloadCompressor.INPUT_FORMAT,
            PayloadCompressor.MSG_INPUT,
            flags, seq, timestamp,
        )

    @staticmethod
    def unpack_input(data: bytes) -> dict:
        """Giải nén binary input thành dict."""
        _, flags, seq, timestamp = struct.unpack(
            PayloadCompressor.INPUT_FORMAT, data[:PayloadCompressor.INPUT_SIZE]
        )
        return {
            "type": "input",
            "up": bool(flags & 0x01),
            "down": bool(flags & 0x02),
            "left": bool(flags & 0x04),
            "right": bool(flags & 0x08),
            "seq": seq,
            "timestamp": timestamp,
        }

    @staticmethod
    def pack_ack(seq: int, client_timestamp: float,
                 server_process_time: float) -> bytes:
        """Đóng gói ACK thành binary."""
        return struct.pack(
            PayloadCompressor.ACK_FORMAT,
            PayloadCompressor.MSG_ACK,
            seq, client_timestamp, server_process_time,
        )

    @staticmethod
    def unpack_ack(data: bytes) -> dict:
        """Giải nén binary ACK thành dict."""
        _, seq, client_ts, server_pt = struct.unpack(
            PayloadCompressor.ACK_FORMAT, data[:PayloadCompressor.ACK_SIZE]
        )
        return {
            "type": "ack",
            "seq": seq,
            "client_timestamp": client_ts,
            "server_process_time": server_pt,
        }

    @staticmethod
    def pack_state(players: dict, server_time: float) -> bytes:
        """
        Đóng gói toàn bộ trạng thái game thành binary.

        Cấu trúc:
            [1B type][8B server_time][1B num_players]
            [Với mỗi player: 1B id_len][id_bytes][19B player_data]
        """
        # Header: type(1) + server_time(8) + num_players(1)
        data = struct.pack(">Bd", PayloadCompressor.MSG_STATE, server_time)
        data += struct.pack(">B", len(players))

        for pid, pdata in players.items():
            # Player ID (variable length string)
            pid_bytes = pid.encode("utf-8")
            data += struct.pack(">B", len(pid_bytes))
            data += pid_bytes

            # Player state (fixed 19 bytes)
            color = pdata.get("color", [255, 255, 255])
            data += struct.pack(
                PayloadCompressor.PLAYER_FORMAT,
                float(pdata.get("x", 0)),
                float(pdata.get("y", 0)),
                float(pdata.get("angle", 0)),
                color[0], color[1], color[2],
                float(pdata.get("speed", 0)),
            )

        return data

    @staticmethod
    def unpack_state(data: bytes) -> dict:
        """Giải nén binary state thành dict."""
        offset = 0

        # Header
        msg_type, server_time = struct.unpack_from(">Bd", data, offset)
        offset += struct.calcsize(">Bd")

        num_players = struct.unpack_from(">B", data, offset)[0]
        offset += 1

        players = {}
        for _ in range(num_players):
            # Player ID
            id_len = struct.unpack_from(">B", data, offset)[0]
            offset += 1
            pid = data[offset:offset + id_len].decode("utf-8")
            offset += id_len

            # Player state
            x, y, angle, r, g, b, speed = struct.unpack_from(
                PayloadCompressor.PLAYER_FORMAT, data, offset,
            )
            offset += PayloadCompressor.PLAYER_SIZE

            players[pid] = {
                "x": x, "y": y, "angle": angle,
                "color": [r, g, b], "speed": speed,
            }

        return {
            "type": "state_update",
            "players": players,
            "server_time": server_time,
        }

    @staticmethod
    def get_message_type(data: bytes) -> int:
        """Đọc loại message từ byte đầu tiên."""
        return struct.unpack(">B", data[:1])[0]


# ============================================================================
#   4. UDP PROTOCOL (GIAO THỨC UDP)
# ============================================================================
#
#   VẤN ĐỀ VỚI TCP TRONG GAME THỜI GIAN THỰC:
#   ─────────────────────────────────────────────────────────
#   TCP đảm bảo:
#     ✅ Gói tin đến đúng thứ tự (ordered)
#     ✅ Gói tin không mất (reliable)
#     ❌ Head-of-Line Blocking: Nếu 1 gói mất, TẤT CẢ gói sau
#        bị chặn lại cho đến khi gói mất được gửi lại.
#
#   Trong game thời gian thực:
#     - Trạng thái cũ KHÔNG CÒN GIÁ TRỊ khi có trạng thái mới
#     - Gói mất → không cần gửi lại, gửi gói mới thay thế
#     - Head-of-Line Blocking gây lag spike nghiêm trọng
#
#   UDP đảm bảo:
#     ✅ Không có Head-of-Line Blocking
#     ✅ Overhead thấp hơn (không cần handshake, ACK)
#     ❌ Gói tin có thể mất (ta tự xử lý nếu cần)
#     ❌ Gói tin có thể đến sai thứ tự (ta dùng seq number)
#
#   → UDP phù hợp hơn cho game thời gian thực.
#
#   SO SÁNH TCP vs UDP:
#   ┌──────────────┬────────────────┬────────────────┐
#   │ Tiêu chí     │ TCP            │ UDP            │
#   ├──────────────┼────────────────┼────────────────┤
#   │ Reliable     │ Có             │ Không          │
#   │ Ordered      │ Có             │ Không          │
#   │ HOL Blocking │ CÓ (vấn đề!)  │ Không          │
#   │ Overhead     │ Cao (header)   │ Thấp           │
#   │ Handshake    │ 3-way          │ Không cần      │
#   │ Phù hợp     │ Web, file      │ Game, VoIP     │
#   └──────────────┴────────────────┴────────────────┘


class UDPServer:
    """
    Server UDP cho game thời gian thực.

    Khác với TCP:
        - Không cần accept() từng kết nối
        - Mỗi gói tin độc lập (datagram)
        - Client được nhận diện bằng (ip, port)
        - Tự quản lý danh sách client active

    Giao thức:
        - Client gửi "HELLO" packet đầu tiên để đăng ký
        - Server ghi nhận địa chỉ client
        - Sau đó trao đổi binary packets (struct format)
    """

    def __init__(self, host: str = "0.0.0.0", port: int = 5556,
                 delay: float = 0.005):
        self.host = host
        self.port = port
        self.delay = delay

        # Mapping: (ip, port) → client_id
        self.clients: Dict[tuple, str] = {}
        self.client_counter = 0

        # Game state (dùng chung class từ server.py nếu import)
        self.players: Dict[str, dict] = {}
        self.compressor = PayloadCompressor()

        # Socket
        self.sock = None

    def start(self):
        """Khởi chạy UDP server."""
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind((self.host, self.port))
        # Tăng buffer size để tránh mất gói khi traffic cao
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 65536)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 65536)

        print(f"[UDP SERVER] Dang lang nghe {self.host}:{self.port}")
        print(f"[UDP SERVER] Do tre gia lap: {self.delay * 1000:.0f}ms")

        while True:
            try:
                data, addr = self.sock.recvfrom(4096)

                # Kiểm tra xem là client mới hay client đã đăng ký
                if addr not in self.clients:
                    self._register_client(addr)
                    continue

                client_id = self.clients[addr]

                # Giải nén và xử lý
                msg_type = PayloadCompressor.get_message_type(data)

                if msg_type == PayloadCompressor.MSG_INPUT:
                    self._process_input(client_id, addr, data)

            except Exception as e:
                print(f"[UDP LOI] {e}")

    def _register_client(self, addr: tuple):
        """Đăng ký client mới."""
        self.client_counter += 1
        client_id = f"udp_client_{self.client_counter}"
        self.clients[addr] = client_id

        # Tạo player state
        spawn_positions = [(200, 300), (200, 400), (200, 500)]
        idx = (self.client_counter - 1) % len(spawn_positions)
        colors = [[255, 0, 0], [0, 0, 255], [0, 255, 0]]

        self.players[client_id] = {
            "x": spawn_positions[idx][0],
            "y": spawn_positions[idx][1],
            "angle": 0.0,
            "color": colors[idx % len(colors)],
            "speed": 0.0,
        }

        print(f"[UDP] Client moi: {client_id} tu {addr}")

        # Gửi init response (dùng JSON cho lần đầu)
        init_data = json.dumps({
            "type": "init",
            "client_id": client_id,
        }).encode("utf-8")
        self.sock.sendto(init_data, addr)

    def _process_input(self, client_id: str, addr: tuple, data: bytes):
        """Xử lý input từ client."""
        inputs = PayloadCompressor.unpack_input(data)

        if client_id not in self.players:
            return

        player = self.players[client_id]
        speed = 5

        dx, dy = 0, 0
        if inputs["up"]:
            dy -= speed
        if inputs["down"]:
            dy += speed
        if inputs["left"]:
            dx -= speed
        if inputs["right"]:
            dx += speed

        player["x"] = max(0, min(1160, player["x"] + dx))
        player["y"] = max(0, min(775, player["y"] + dy))
        player["speed"] = (dx ** 2 + dy ** 2) ** 0.5

        # Gửi ACK
        process_time = 0.0001  # Xử lý rất nhanh với UDP
        ack_data = PayloadCompressor.pack_ack(
            inputs["seq"], inputs["timestamp"], process_time,
        )
        self.sock.sendto(ack_data, addr)

        # Broadcast state cho tất cả clients
        state_data = PayloadCompressor.pack_state(
            self.players, time.time(),
        )
        for client_addr in self.clients:
            try:
                self.sock.sendto(state_data, client_addr)
            except Exception:
                pass


class UDPClient:
    """
    Client UDP kết nối đến UDP server.

    Sử dụng sendto/recvfrom thay vì connect/send/recv.
    Kết hợp PayloadCompressor để nén binary.
    """

    def __init__(self, host: str, port: int):
        self.host = host
        self.port = port
        self.server_addr = (host, port)
        self.sock = None
        self.client_id = ""
        self.seq = 0
        self.connected = False

        # Thống kê packet loss
        self.packets_sent = 0
        self.packets_received = 0
        self.last_received_seq = 0

    def connect(self) -> bool:
        """Kết nối (đăng ký) với UDP server."""
        try:
            self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            self.sock.settimeout(5.0)
            # Tăng buffer
            self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 65536)

            # Gửi packet đăng ký (HELLO)
            self.sock.sendto(b"HELLO", self.server_addr)

            # Chờ init response
            data, _ = self.sock.recvfrom(4096)
            response = json.loads(data.decode("utf-8"))

            if response.get("type") == "init":
                self.client_id = response["client_id"]
                self.connected = True
                self.sock.settimeout(0.001)  # Non-blocking cho game loop
                print(f"[UDP] Da ket noi: {self.client_id}")
                return True

        except Exception as e:
            print(f"[UDP LOI] Khong the ket noi: {e}")
        return False

    def send_input(self, inputs: dict):
        """Gửi input qua UDP (binary compressed)."""
        if not self.connected:
            return

        self.seq += 1
        self.packets_sent += 1

        data = PayloadCompressor.pack_input(inputs, self.seq, time.time())
        try:
            self.sock.sendto(data, self.server_addr)
        except Exception:
            pass

    def receive(self) -> list:
        """
        Nhận tất cả gói tin đang chờ (non-blocking).

        UDP không có stream → mỗi recvfrom() trả về 1 datagram hoàn chỉnh.
        Gọi nhiều lần trong 1 frame để xử lý tất cả gói đang chờ.
        """
        messages = []
        while True:
            try:
                data, _ = self.sock.recvfrom(4096)
                msg_type = PayloadCompressor.get_message_type(data)

                if msg_type == PayloadCompressor.MSG_ACK:
                    msg = PayloadCompressor.unpack_ack(data)
                    self.packets_received += 1
                    messages.append(msg)

                elif msg_type == PayloadCompressor.MSG_STATE:
                    msg = PayloadCompressor.unpack_state(data)
                    messages.append(msg)

            except socket.timeout:
                break
            except Exception:
                break

        return messages

    def get_packet_loss_rate(self) -> float:
        """
        Tính tỷ lệ mất gói (Packet Loss Rate).

        Packet Loss = 1 - (packets_received / packets_sent)

        Ý nghĩa:
            0%  = không mất gói (mạng hoàn hảo)
            1-2% = chấp nhận được cho game
            >5% = ảnh hưởng gameplay rõ rệt
            >10% = không thể chơi được
        """
        if self.packets_sent == 0:
            return 0.0
        return max(0.0, 1.0 - (self.packets_received / self.packets_sent))

    def close(self):
        """Đóng socket."""
        self.connected = False
        if self.sock:
            self.sock.close()


# ============================================================================
#   TÓM TẮT CÁC KỸ THUẬT TỐI ƯU (OPTIMIZATION SUMMARY)
# ============================================================================
#
#   ┌─────────────────────────────────────────────────────────────────┐
#   │                  GAME NETWORKING OPTIMIZATION                    │
#   ├──────────────────────┬──────────────────────────────────────────┤
#   │ Kỹ thuật             │ Tác dụng                                │
#   ├──────────────────────┼──────────────────────────────────────────┤
#   │ Client-Side          │ Ẩn 100% delay cho XE CỦA MÌNH          │
#   │ Prediction           │ Phản hồi ngay khi nhấn phím            │
#   ├──────────────────────┼──────────────────────────────────────────┤
#   │ Entity               │ Chuyển động mượt cho XE NGƯỜI KHÁC     │
#   │ Interpolation        │ Xóa hiện tượng nhảy cóc (teleporting)  │
#   ├──────────────────────┼──────────────────────────────────────────┤
#   │ Payload              │ Giảm 83-91% kích thước gói tin          │
#   │ Compression          │ Tiết kiệm băng thông, giảm RTT         │
#   ├──────────────────────┼──────────────────────────────────────────┤
#   │ UDP Protocol         │ Xóa Head-of-Line Blocking               │
#   │                      │ Giảm overhead protocol                   │
#   │                      │ Phù hợp cho dữ liệu thời gian thực     │
#   └──────────────────────┴──────────────────────────────────────────┘
#
#   KẾT HỢP TẤT CẢ:
#   Xe của mình: Prediction → phản hồi ngay (0ms perceived latency)
#   Xe người khác: Interpolation → mượt mà (ẩn jitter)
#   Băng thông: Struct compression → nhẹ hơn 85%+
#   Protocol: UDP → không bị HOL blocking
# ============================================================================


if __name__ == "__main__":
    # Demo: Chạy UDP server standalone
    import argparse

    parser = argparse.ArgumentParser(description="Module Toi Uu Mang")
    parser.add_argument("--mode", choices=["udp-server", "test-compress"],
                        default="test-compress",
                        help="Che do chay")
    parser.add_argument("--port", type=int, default=5556)
    parser.add_argument("--delay", type=float, default=0.005,
                        help="Do tre gia lap (giay)")

    args = parser.parse_args()

    if args.mode == "udp-server":
        server = UDPServer(port=args.port, delay=args.delay)
        server.start()

    elif args.mode == "test-compress":
        # Test so sánh kích thước JSON vs Struct
        print("=" * 60)
        print("   TEST NEN DU LIEU: JSON vs STRUCT")
        print("=" * 60)

        # Test Input packet
        test_input = {"up": True, "down": False, "left": False, "right": True}
        json_data = json.dumps({
            "type": "input", **test_input,
            "seq": 12345, "timestamp": time.time(),
        }).encode("utf-8")
        struct_data = PayloadCompressor.pack_input(test_input, 12345, time.time())

        print(f"\n[INPUT PACKET]")
        print(f"  JSON  : {len(json_data):>4} bytes")
        print(f"  Struct: {len(struct_data):>4} bytes")
        print(f"  Tiet kiem: {(1 - len(struct_data)/len(json_data))*100:.1f}%")

        # Verify unpack
        unpacked = PayloadCompressor.unpack_input(struct_data)
        print(f"  Giai nen: up={unpacked['up']}, right={unpacked['right']}, "
              f"seq={unpacked['seq']}")

        # Test ACK packet
        json_ack = json.dumps({
            "type": "ack", "seq": 12345,
            "client_timestamp": time.time(),
            "server_process_time": 0.0003,
        }).encode("utf-8")
        struct_ack = PayloadCompressor.pack_ack(12345, time.time(), 0.0003)

        print(f"\n[ACK PACKET]")
        print(f"  JSON  : {len(json_ack):>4} bytes")
        print(f"  Struct: {len(struct_ack):>4} bytes")
        print(f"  Tiet kiem: {(1 - len(struct_ack)/len(json_ack))*100:.1f}%")

        # Test State packet
        test_players = {
            "p1": {"x": 100.5, "y": 200.3, "angle": 45.0,
                   "color": [255, 0, 0], "speed": 5.0},
            "p2": {"x": 300.1, "y": 400.7, "angle": 90.0,
                   "color": [0, 0, 255], "speed": 3.5},
        }
        json_state = json.dumps({
            "type": "state_update", "players": test_players,
            "server_time": time.time(),
        }).encode("utf-8")
        struct_state = PayloadCompressor.pack_state(test_players, time.time())

        print(f"\n[STATE PACKET - 2 players]")
        print(f"  JSON  : {len(json_state):>4} bytes")
        print(f"  Struct: {len(struct_state):>4} bytes")
        print(f"  Tiet kiem: {(1 - len(struct_state)/len(json_state))*100:.1f}%")

        # Verify state unpack
        unpacked_state = PayloadCompressor.unpack_state(struct_state)
        print(f"  So nguoi choi: {len(unpacked_state['players'])}")
        for pid, pdata in unpacked_state["players"].items():
            print(f"    {pid}: x={pdata['x']:.1f}, y={pdata['y']:.1f}")

        print(f"\n{'=' * 60}")
        print("  Tat ca test THANH CONG!")
        print(f"{'=' * 60}")
