"""
=============================================================================
  SERVER.PY - Máy chủ Game Đua Xe 2D Thời Gian Thực
=============================================================================
  Mô tả:
    Máy chủ xử lý nhiều client đồng thời bằng asyncio.
    Nhận input di chuyển từ client, xử lý trạng thái game,
    và broadcast trạng thái mới nhất cho tất cả client.

  Tính năng chính:
    1. Xử lý đa client (multi-client) bằng asyncio
    2. Mô phỏng độ trễ mạng (Latency Simulator) cho các vùng địa lý khác nhau
    3. Theo dõi thời  gian xử lý phía server (server processing time)
    4. Protocol: TCP (sẽ được mở rộng sang UDP ở bước tối ưu)

  Luồng hoạt động mạng (Network Flow):
    Client gửi input → Server nhận → Chèn độ trễ giả lập →
    Cập nhật trạng thái → Gửi broadcast trạng thái → Client nhận & render

  Cách chạy:
    python server.py [--delay <tên_vùng>] [--port <cổng>]
    Ví dụ: python server.py --delay singapore --port 5555
=============================================================================
"""

import asyncio
import json
import time
import argparse
import struct
from typing import Dict, Optional

# ============================================================================
#   CẤU HÌNH MÔ PHỎNG ĐỘ TRỄ (LATENCY SIMULATION CONFIG)
# ============================================================================
# Đơn vị: giây (seconds)
# Các giá trị này mô phỏng thời gian truyền tải mạng thực tế
# từ vị trí client đến server ở các vùng địa lý khác nhau.
# Độ trễ thực tế = delay_config / 2 (một chiều) x 2 = RTT
DELAY_PROFILES = {
    "localhost":  0.005,   # 5ms   - Server cục bộ (cùng máy)
    "singapore":  0.040,   # 40ms  - Server Singapore (Đông Nam Á)
    "us":         0.250,   # 250ms - Server Mỹ (xuyên Thái Bình Dương)
}

# ============================================================================
#   CẤU HÌNH TRÒ CHƠI (GAME CONFIG)
# ============================================================================
MAP_WIDTH = 1200       # Chiều rộng bản đồ (pixels)
MAP_HEIGHT = 800       # Chiều cao bản đồ (pixels)
CAR_SPEED = 5          # Tốc độ di chuyển xe (pixels/frame)
CAR_WIDTH = 40         # Chiều rộng xe
CAR_HEIGHT = 25        # Chiều cao xe

# Màu sắc xe cho từng client (tối đa 6 người chơi)
CAR_COLORS = [
    [255, 0, 0],      # Đỏ
    [0, 0, 255],      # Xanh dương
    [0, 255, 0],      # Xanh lá
    [255, 255, 0],    # Vàng
    [255, 0, 255],    # Hồng
    [0, 255, 255],    # Cyan
]

# ============================================================================
#   QUẢN LÝ TRẠNG THÁI GAME (GAME STATE MANAGER)
# ============================================================================
# Lưu trữ toàn bộ trạng thái của trò chơi bao gồm:
#   - Vị trí, góc quay, và thuộc tính của mỗi xe
#   - Bộ đếm client kết nối
#   - Mapping giữa client_id và player data

# Vị trí spawn mặc định cho các người chơi
SPAWN_POSITIONS = [
    (200, 300), (200, 400), (200, 500),
    (200, 600), (200, 200), (200, 100),
]


class GameState:
    """
    Quản lý toàn bộ trạng thái trò chơi phía server.

    Mỗi người chơi (player) được lưu với cấu trúc:
    {
        "x": float,          # Vị trí X
        "y": float,          # Vị trí Y
        "angle": float,      # Góc quay (degrees)
        "color": [r, g, b],  # Màu xe
        "name": str,         # Tên hiển thị
        "lap": int,          # Số vòng đã hoàn thành
        "speed": float,      # Tốc độ hiện tại
    }
    """

    def __init__(self):
        self.players: Dict[str, dict] = {}
        self.next_player_index = 0
        self.start_time = time.time()

    def add_player(self, client_id: str) -> dict:
        """Thêm người chơi mới vào game, trả về dữ liệu player."""
        idx = self.next_player_index % len(CAR_COLORS)
        spawn = SPAWN_POSITIONS[idx % len(SPAWN_POSITIONS)]

        player_data = {
            "x": spawn[0],
            "y": spawn[1],
            "angle": 0.0,
            "color": CAR_COLORS[idx],
            "name": f"Player_{self.next_player_index + 1}",
            "lap": 0,
            "speed": 0.0,
        }
        self.players[client_id] = player_data
        self.next_player_index += 1
        return player_data

    def remove_player(self, client_id: str):
        """Xóa người chơi khi ngắt kết nối."""
        if client_id in self.players:
            del self.players[client_id]

    def process_input(self, client_id: str, inputs: dict) -> Optional[dict]:
        """
        Xử lý input di chuyển từ client.

        Tham số inputs có dạng:
        {
            "up": bool,
            "down": bool,
            "left": bool,
            "right": bool,
            "seq": int,        # Sequence number để đồng bộ
            "timestamp": float # Thời điểm client gửi (dùng tính RTT)
        }

        Logic di chuyển:
            - Up/Down: Di chuyển theo trục Y (lên/xuống)
            - Left/Right: Di chuyển theo trục X (trái/phải)
            - Giới hạn vị trí trong phạm vi bản đồ (clamping)
        """
        if client_id not in self.players:
            return None

        player = self.players[client_id]
        dx, dy = 0, 0

        # Tính vector di chuyển dựa trên input
        if inputs.get("up"):
            dy -= CAR_SPEED
        if inputs.get("down"):
            dy += CAR_SPEED
        if inputs.get("left"):
            dx -= CAR_SPEED
        if inputs.get("right"):
            dx += CAR_SPEED

        # Cập nhật vị trí mới
        player["x"] += dx
        player["y"] += dy

        # Tính tốc độ hiện tại (magnitude của vector di chuyển)
        player["speed"] = (dx ** 2 + dy ** 2) ** 0.5

        # Giới hạn vị trí trong bản đồ (Clamping)
        # Đảm bảo xe không chạy ra ngoài biên bản đồ
        player["x"] = max(0, min(MAP_WIDTH - CAR_WIDTH, player["x"]))
        player["y"] = max(0, min(MAP_HEIGHT - CAR_HEIGHT, player["y"]))

        return player

    def get_full_state(self) -> dict:
        """Trả về toàn bộ trạng thái game để broadcast cho clients."""
        return {
            "players": self.players,
            "server_time": time.time(),
            "uptime": time.time() - self.start_time,
        }


# ============================================================================
#   XỬ LÝ KẾT NỐI CLIENT (CLIENT CONNECTION HANDLER)
# ============================================================================

class ClientHandler:
    """
    Xử lý kết nối TCP cho mỗi client.

    Giao thức truyền dữ liệu (Wire Protocol):
        - Mỗi message được đóng gói: [4 bytes độ dài][JSON payload]
        - 4 bytes đầu (big-endian uint32) chứa kích thước payload
        - Payload là chuỗi JSON mã hóa UTF-8

    Luồng xử lý:
        1. Client kết nối → Server gán ID & gửi thông tin khởi tạo
        2. Vòng lặp nhận input → xử lý → gửi trạng thái
        3. Client ngắt kết nối → Dọn dẹp tài nguyên
    """

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter,
                 client_id: str, game_state: GameState, delay: float,
                 all_writers: dict):
        self.reader = reader
        self.writer = writer
        self.client_id = client_id
        self.game_state = game_state
        self.delay = delay  # Độ trễ giả lập (giây)
        self.all_writers = all_writers  # Tham chiếu đến tất cả writer
        self.running = True

    async def send_message(self, data: dict):
        """
        Gửi message đến client với giao thức đóng gói.

        Cấu trúc gói tin:
        +----------------+------------------+
        | 4 bytes length | JSON payload     |
        | (big-endian)   | (UTF-8 encoded)  |
        +----------------+------------------+
        """
        try:
            payload = json.dumps(data).encode("utf-8")
            # Đóng gói: struct ">I" = big-endian unsigned int (4 bytes)
            header = struct.pack(">I", len(payload))
            self.writer.write(header + payload)
            await self.writer.drain()
        except (ConnectionResetError, BrokenPipeError):
            self.running = False

    async def recv_message(self) -> Optional[dict]:
        """
        Nhận message từ client, giải mã giao thức đóng gói.

        Trả về None nếu kết nối bị đóng hoặc lỗi.
        """
        try:
            # Đọc 4 bytes header chứa kích thước payload
            header = await self.reader.readexactly(4)
            msg_len = struct.unpack(">I", header)[0]

            # Giới hạn kích thước message để tránh tấn công DoS
            if msg_len > 65536:
                print(f"[CẢNH BÁO] Client {self.client_id} gửi gói tin quá lớn: {msg_len} bytes")
                return None

            # Đọc payload theo kích thước đã biết
            payload = await self.reader.readexactly(msg_len)
            return json.loads(payload.decode("utf-8"))

        except (asyncio.IncompleteReadError, ConnectionResetError, BrokenPipeError):
            return None

    async def broadcast_state(self):
        """
        Phát trạng thái game đến TẤT CẢ clients đang kết nối.

        Đây là mô hình "authoritative server":
        Server là nguồn sự thật duy nhất (single source of truth).
        Mọi client đều nhận cùng một trạng thái.
        """
        state = self.game_state.get_full_state()
        state["type"] = "state_update"

        # Gửi cho tất cả client đang hoạt động
        disconnected = []
        for cid, handler in self.all_writers.items():
            try:
                await handler.send_message(state)
            except Exception:
                disconnected.append(cid)

        # Dọn dẹp client đã ngắt kết nối
        for cid in disconnected:
            if cid in self.all_writers:
                del self.all_writers[cid]

    async def handle(self):
        """
        Vòng lặp chính xử lý client.

        Quy trình mỗi frame:
            1. Nhận input từ client
            2. (Mô phỏng) Chờ delay giả lập → mô phỏng khoảng cách địa lý
            3. Xử lý input, cập nhật game state
            4. Tính thời gian xử lý server
            5. Gửi phản hồi (bao gồm timestamp để client tính RTT)
            6. Broadcast trạng thái cho tất cả clients
        """
        # === BƯỚC 1: Đăng ký người chơi mới ===
        player_data = self.game_state.add_player(self.client_id)
        addr = self.writer.get_extra_info("peername")
        print(f"[KẾT NỐI] Client {self.client_id} từ {addr} - "
              f"Tên: {player_data['name']}")

        # Gửi thông tin khởi tạo cho client
        init_msg = {
            "type": "init",
            "client_id": self.client_id,
            "player": player_data,
            "map_size": [MAP_WIDTH, MAP_HEIGHT],
            "car_size": [CAR_WIDTH, CAR_HEIGHT],
        }
        await self.send_message(init_msg)

        # === BƯỚC 2: Vòng lặp xử lý chính ===
        while self.running:
            # 2a. Nhận input từ client
            msg = await self.recv_message()
            if msg is None:
                break  # Client ngắt kết nối

            if msg.get("type") == "input":
                # 2b. MÔ PHỎNG ĐỘ TRỄ MẠNG
                # ────────────────────────────────────────────────
                # Chèn delay nhân tạo để giả lập thời gian truyền
                # tải mạng từ các vị trí địa lý khác nhau.
                # Delay chia 2 vì đây chỉ là chiều nhận (one-way).
                # Chiều gửi response cũng sẽ có delay tương tự.
                # ────────────────────────────────────────────────
                if self.delay > 0:
                    await asyncio.sleep(self.delay / 2)

                # 2c. Xử lý input & đo thời gian server
                process_start = time.perf_counter()
                self.game_state.process_input(self.client_id, msg)
                process_time = time.perf_counter() - process_start

                # 2d. Mô phỏng delay chiều gửi (server → client)
                if self.delay > 0:
                    await asyncio.sleep(self.delay / 2)

                # 2e. Gửi ACK (xác nhận) cho client gửi input
                ack = {
                    "type": "ack",
                    "seq": msg.get("seq", 0),
                    "client_timestamp": msg.get("timestamp", 0),
                    "server_process_time": process_time,
                    "server_time": time.time(),
                }
                await self.send_message(ack)

                # 2f. Broadcast trạng thái game cho tất cả clients
                await self.broadcast_state()

        # === BƯỚC 3: Dọn dẹp khi client ngắt kết nối ===
        self.game_state.remove_player(self.client_id)
        if self.client_id in self.all_writers:
            del self.all_writers[self.client_id]
        self.writer.close()
        print(f"[NGẮT KẾT NỐI] Client {self.client_id}")


# ============================================================================
#   LỚP SERVER CHÍNH (MAIN SERVER CLASS)
# ============================================================================

class GameServer:
    """
    Server chính quản lý vòng đời kết nối và game state.

    Tham số:
        host: Địa chỉ IP lắng nghe (mặc định: 0.0.0.0 - tất cả interface)
        port: Cổng TCP lắng nghe
        delay_profile: Tên profile độ trễ (localhost/singapore/us)
    """

    def __init__(self, host: str = "0.0.0.0", port: int = 5555,
                 delay_profile: str = "localhost"):
        self.host = host
        self.port = port
        self.delay = DELAY_PROFILES.get(delay_profile, 0.005)
        self.delay_profile = delay_profile
        self.game_state = GameState()
        self.client_handlers: Dict[str, ClientHandler] = {}
        self.client_counter = 0

    async def handle_new_connection(self, reader: asyncio.StreamReader,
                                    writer: asyncio.StreamWriter):
        """Callback khi có client mới kết nối."""
        self.client_counter += 1
        client_id = f"client_{self.client_counter}"

        handler = ClientHandler(
            reader, writer, client_id,
            self.game_state, self.delay,
            self.client_handlers,
        )
        self.client_handlers[client_id] = handler

        try:
            await handler.handle()
        except Exception as e:
            print(f"[LỖI] Client {client_id}: {e}")
        finally:
            self.game_state.remove_player(client_id)
            if client_id in self.client_handlers:
                del self.client_handlers[client_id]
            try:
                writer.close()
            except Exception:
                pass

    async def start(self):
        """Khởi chạy server."""
        server = await asyncio.start_server(
            self.handle_new_connection,
            self.host,
            self.port,
        )

        print("=" * 60)
        print("   🏎️  GAME SERVER ĐUA XE 2D - THỜI GIAN THỰC")
        print("=" * 60)
        print(f"   Địa chỉ     : {self.host}:{self.port}")
        print(f"   Vùng giả lập: {self.delay_profile.upper()}")
        print(f"   Độ trễ RTT  : {self.delay * 1000:.0f}ms")
        print(f"   Bản đồ      : {MAP_WIDTH}x{MAP_HEIGHT}")
        print("=" * 60)
        print("   Đang chờ kết nối từ các client...\n")

        async with server:
            await server.serve_forever()


# ============================================================================
#   ĐIỂM KHỞI CHẠY (ENTRY POINT)
# ============================================================================

def main():
    """Hàm khởi chạy server với tham số dòng lệnh."""
    parser = argparse.ArgumentParser(
        description="Game Server Đua Xe 2D - Đo Lường Độ Trễ Mạng"
    )
    parser.add_argument(
        "--delay", type=str, default="localhost",
        choices=list(DELAY_PROFILES.keys()),
        help="Profile mô phỏng độ trễ (mặc định: localhost)"
    )
    parser.add_argument(
        "--port", type=int, default=5555,
        help="Cổng TCP lắng nghe (mặc định: 5555)"
    )
    parser.add_argument(
        "--host", type=str, default="0.0.0.0",
        help="Địa chỉ IP lắng nghe (mặc định: 0.0.0.0)"
    )

    args = parser.parse_args()

    server = GameServer(
        host=args.host,
        port=args.port,
        delay_profile=args.delay,
    )

    try:
        asyncio.run(server.start())
    except KeyboardInterrupt:
        print("\n[DỪNG] Server đã được tắt.")


if __name__ == "__main__":
    main()
