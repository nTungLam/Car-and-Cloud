"""
=============================================================================
  CLIENT_OPTIMIZED.PY - Client Đã Tối Ưu Hóa
=============================================================================
  Mô tả:
    Phiên bản client nâng cao, tích hợp tất cả kỹ thuật tối ưu:
      1. Client-Side Prediction →  xe mình phản hồi ngay
      2. Entity Interpolation → xe người khác di chuyển mượt
      3. Payload Compression → giảm băng thông 85%+
      4. Hỗ trợ TCP + UDP (chuyển đổi qua tham số)

  So sánh với client.py gốc:
  ┌──────────────────┬───────────────┬──────────────────────┐
  │ Tiêu chí         │ client.py     │ client_optimized.py  │
  ├──────────────────┼───────────────┼──────────────────────┤
  │ Phản hồi input   │ Chờ server    │ Ngay lập tức         │
  │ Xe người khác    │ Nhảy cóc      │ Nội suy mượt         │
  │ Kích thước gói   │ ~120 bytes    │ ~14 bytes            │
  │ Protocol         │ TCP only      │ TCP + UDP            │
  │ Perceived lag    │ = RTT         │ ≈ 0ms (cho xe mình)  │
  └──────────────────┴───────────────┴──────────────────────┘

  Cách chạy:
    python client_optimized.py --host 127.0.0.1 --port 5555 --env singapore
    python client_optimized.py --udp --port 5556 --env us
=============================================================================
"""

import pygame
import socket
import struct
import json
import time
import csv
import threading
import argparse
import os
from collections import deque
from typing import Optional, Dict

# Import các module tối ưu
from optimizer import (
    ClientSidePredictor,
    EntityInterpolator,
    PayloadCompressor,
    UDPClient,
)

# ============================================================================
#   CẤU HÌNH (CONFIG)
# ============================================================================
FPS_TARGET = 60
WINDOW_WIDTH = 1200
WINDOW_HEIGHT = 800
CAR_WIDTH = 40
CAR_HEIGHT = 25
CAR_SPEED = 5

# Màu sắc UI
COLOR_GRASS = (46, 125, 50)
COLOR_TRACK = (55, 65, 75)
COLOR_TRACK_LINE = (200, 200, 200)
COLOR_BORDER = (100, 100, 100)
COLOR_TEXT = (238, 238, 238)
COLOR_FINISH = (255, 215, 0)
COLOR_PING_GOOD = (0, 230, 118)
COLOR_PING_MED = (255, 193, 7)
COLOR_PING_BAD = (244, 67, 54)


# ============================================================================
#   QUẢN LÝ MẠNG TCP (TCP NETWORK - GIỮ NGUYÊN TƯƠNG THÍCH)
# ============================================================================

class TCPNetworkManager:
    """Quản lý kết nối TCP (tương thích với server.py gốc)."""

    def __init__(self, host: str, port: int):
        self.host = host
        self.port = port
        self.sock: Optional[socket.socket] = None
        self.connected = False
        self.running = True
        self.recv_queue = deque(maxlen=100)
        self.seq_counter = 0
        self._send_lock = threading.Lock()

    def connect(self) -> bool:
        try:
            self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            self.sock.settimeout(5.0)
            self.sock.connect((self.host, self.port))
            self.sock.settimeout(None)
            self.connected = True
            return True
        except (socket.error, OSError) as e:
            print(f"[LOI TCP] Khong the ket noi: {e}")
            return False

    def send_message(self, data: dict):
        if not self.connected:
            return
        try:
            payload = json.dumps(data).encode("utf-8")
            header = struct.pack(">I", len(payload))
            with self._send_lock:
                self.sock.sendall(header + payload)
        except (socket.error, OSError):
            self.connected = False

    def _recv_exact(self, n: int) -> Optional[bytes]:
        data = b""
        while len(data) < n:
            try:
                chunk = self.sock.recv(n - len(data))
                if not chunk:
                    return None
                data += chunk
            except (socket.error, OSError):
                return None
        return data

    def recv_message(self) -> Optional[dict]:
        header = self._recv_exact(4)
        if header is None:
            return None
        msg_len = struct.unpack(">I", header)[0]
        if msg_len > 65536:
            return None
        payload = self._recv_exact(msg_len)
        if payload is None:
            return None
        return json.loads(payload.decode("utf-8"))

    def start_receiver_thread(self):
        def receiver_loop():
            while self.running and self.connected:
                msg = self.recv_message()
                if msg is None:
                    self.connected = False
                    break
                self.recv_queue.append(msg)
        thread = threading.Thread(target=receiver_loop, daemon=True)
        thread.start()

    def send_input(self, keys_pressed: dict) -> int:
        self.seq_counter += 1
        msg = {
            "type": "input",
            "seq": self.seq_counter,
            "timestamp": time.time(),
            **keys_pressed,
        }
        self.send_message(msg)
        return self.seq_counter

    def get_pending_messages(self) -> list:
        msgs = []
        while self.recv_queue:
            msgs.append(self.recv_queue.popleft())
        return msgs

    def close(self):
        self.running = False
        self.connected = False
        if self.sock:
            try:
                self.sock.close()
            except Exception:
                pass


# ============================================================================
#   GHI LOG ĐỘ TRỄ (LATENCY LOGGER)
# ============================================================================

class LatencyLogger:
    """Ghi log RTT vào CSV (giống client.py gốc)."""

    def __init__(self, filename: str = "latency_log.csv", environment: str = "localhost"):
        self.filename = filename
        self.environment = environment
        self.file = None
        self.writer = None

    def open(self):
        file_exists = os.path.exists(self.filename) and os.path.getsize(self.filename) > 0
        self.file = open(self.filename, "a", newline="", encoding="utf-8")
        self.writer = csv.writer(self.file)
        if not file_exists:
            self.writer.writerow([
                "timestamp", "rtt_ms", "server_process_ms",
                "environment", "seq",
            ])
            self.file.flush()

    def log(self, rtt_ms: float, server_process_ms: float, seq: int):
        if self.writer:
            self.writer.writerow([
                f"{time.time():.6f}", f"{rtt_ms:.3f}",
                f"{server_process_ms:.3f}", self.environment, seq,
            ])
            self.file.flush()

    def close(self):
        if self.file:
            self.file.close()


# ============================================================================
#   TELEMETRY (THEO DÕI HIỆU NĂNG)
# ============================================================================

class Telemetry:
    """Theo dõi các chỉ số hiệu năng mạng."""

    def __init__(self, window_size: int = 60):
        self.rtt_window = deque(maxlen=window_size)
        self.current_rtt = 0.0
        self.avg_rtt = 0.0
        self.jitter = 0.0
        self.min_rtt = float("inf")
        self.max_rtt = 0.0
        self.packets_sent = 0
        self.packets_received = 0
        self.prediction_corrections = 0  # Số lần prediction bị sửa

    def update_rtt(self, rtt_ms: float):
        self.current_rtt = rtt_ms
        self.rtt_window.append(rtt_ms)
        self.packets_received += 1
        self.min_rtt = min(self.min_rtt, rtt_ms)
        self.max_rtt = max(self.max_rtt, rtt_ms)
        if self.rtt_window:
            self.avg_rtt = sum(self.rtt_window) / len(self.rtt_window)
        if len(self.rtt_window) > 1:
            mean = self.avg_rtt
            variance = sum((x - mean) ** 2 for x in self.rtt_window)
            self.jitter = (variance / len(self.rtt_window)) ** 0.5

    def get_ping_color(self) -> tuple:
        if self.current_rtt < 50:
            return COLOR_PING_GOOD
        elif self.current_rtt < 150:
            return COLOR_PING_MED
        else:
            return COLOR_PING_BAD


# ============================================================================
#   RENDERER TỐI ƯU (OPTIMIZED RENDERER)
# ============================================================================

class OptimizedRenderer:
    """
    Vẽ đồ họa game với thông tin tối ưu bổ sung.

    So với GameRenderer gốc, thêm:
        - Hiển thị trạng thái Prediction (dự đoán đúng/sai)
        - Hiển thị Interpolation delay
        - So sánh vị trí predicted vs server
        - Chỉ báo Protocol (TCP/UDP)
    """

    def __init__(self, screen: pygame.Surface):
        self.screen = screen
        self.font_large = pygame.font.SysFont("consolas", 24, bold=True)
        self.font_medium = pygame.font.SysFont("consolas", 18)
        self.font_small = pygame.font.SysFont("consolas", 14)

    def draw_track(self):
        """Vẽ đường đua (giống client.py gốc)."""
        self.screen.fill(COLOR_GRASS)

        track_rect = pygame.Rect(80, 80, WINDOW_WIDTH - 160, WINDOW_HEIGHT - 160)
        pygame.draw.rect(self.screen, COLOR_TRACK, track_rect)
        pygame.draw.rect(self.screen, COLOR_BORDER, track_rect, 3)

        island_rect = pygame.Rect(250, 220, WINDOW_WIDTH - 500, WINDOW_HEIGHT - 440)
        pygame.draw.rect(self.screen, COLOR_GRASS, island_rect)
        pygame.draw.rect(self.screen, COLOR_BORDER, island_rect, 3)

        # Vạch kẻ đường giữa
        mid_rect = pygame.Rect(165, 150, WINDOW_WIDTH - 330, WINDOW_HEIGHT - 300)
        dash_len, gap_len = 30, 20
        for x in range(mid_rect.left, mid_rect.right, dash_len + gap_len):
            end_x = min(x + dash_len, mid_rect.right)
            pygame.draw.line(self.screen, COLOR_TRACK_LINE,
                             (x, mid_rect.top), (end_x, mid_rect.top), 2)
            pygame.draw.line(self.screen, COLOR_TRACK_LINE,
                             (x, mid_rect.bottom), (end_x, mid_rect.bottom), 2)
        for y in range(mid_rect.top, mid_rect.bottom, dash_len + gap_len):
            end_y = min(y + dash_len, mid_rect.bottom)
            pygame.draw.line(self.screen, COLOR_TRACK_LINE,
                             (mid_rect.left, y), (mid_rect.left, end_y), 2)
            pygame.draw.line(self.screen, COLOR_TRACK_LINE,
                             (mid_rect.right, y), (mid_rect.right, end_y), 2)

        # Vạch đích
        for i in range(12):
            for j in range(2):
                color = (255, 255, 255) if (i + j) % 2 == 0 else (0, 0, 0)
                pygame.draw.rect(self.screen, color,
                                 (150 + j * 15, 80 + i * 12, 15, 12))

    def draw_car(self, x: float, y: float, color: tuple,
                 name: str, is_self: bool = False,
                 ghost_x: float = None, ghost_y: float = None):
        """
        Vẽ một xe với tùy chọn ghost (vị trí server).

        Khi Client-Side Prediction hoạt động:
        - Xe chính (predicted position): màu đầy đủ
        - Ghost (server position): màu nhạt, bán trong suốt

        Ghost giúp trực quan hóa sự khác biệt giữa
        prediction và authoritative state.
        """
        ix, iy = int(x), int(y)

        # Vẽ ghost (vị trí server) nếu có và khác vị trí predicted
        if ghost_x is not None and ghost_y is not None:
            gx, gy = int(ghost_x), int(ghost_y)
            dist = ((ix - gx) ** 2 + (iy - gy) ** 2) ** 0.5
            if dist > 2:  # Chỉ vẽ ghost nếu khác biệt đáng kể
                ghost_color = (color[0] // 3, color[1] // 3, color[2] // 3)
                ghost_rect = pygame.Rect(gx, gy, CAR_WIDTH, CAR_HEIGHT)
                pygame.draw.rect(self.screen, ghost_color, ghost_rect)
                pygame.draw.rect(self.screen, (80, 80, 80), ghost_rect, 1)
                # Nhãn "SERVER"
                label = self.font_small.render("SERVER", True, (150, 150, 150))
                self.screen.blit(label, (gx, gy - 15))

        # Shadow
        pygame.draw.rect(self.screen, (20, 20, 20),
                         (ix + 3, iy + 3, CAR_WIDTH, CAR_HEIGHT))

        # Thân xe
        car_rect = pygame.Rect(ix, iy, CAR_WIDTH, CAR_HEIGHT)
        pygame.draw.rect(self.screen, color, car_rect)

        # Viền
        if is_self:
            pygame.draw.rect(self.screen, (255, 255, 255), car_rect, 3)
        else:
            pygame.draw.rect(self.screen, (50, 50, 50), car_rect, 1)

        # Kính chắn gió
        windshield_color = tuple(min(255, c + 60) for c in color)
        pygame.draw.rect(self.screen, windshield_color,
                         (ix + CAR_WIDTH - 10, iy + 4, 8, CAR_HEIGHT - 8))

        # Tên
        name_surf = self.font_small.render(name, True, COLOR_TEXT)
        self.screen.blit(name_surf,
                         name_surf.get_rect(centerx=ix + CAR_WIDTH // 2,
                                            bottom=iy - 5))

    def draw_hud(self, telemetry: Telemetry, fps: float,
                 environment: str, connected: bool,
                 protocol: str, prediction_on: bool):
        """
        HUD mở rộng với thông tin tối ưu hóa.

        Thêm các dòng:
            - Protocol: TCP / UDP
            - Prediction: BẬT / TẮT
            - Prediction Corrections: số lần sửa lỗi
            - Interpolation: BẬT
        """
        hud_surface = pygame.Surface((380, 300), pygame.SRCALPHA)
        hud_surface.fill((0, 0, 0, 180))
        self.screen.blit(hud_surface, (10, 10))
        pygame.draw.rect(self.screen, (80, 80, 80), (10, 10, 380, 300), 2)

        x, y = 20, 18

        # Tiêu đề
        self.screen.blit(
            self.font_large.render("GAME DUA XE 2D (TOI UU)", True, COLOR_FINISH),
            (x, y),
        )
        y += 32

        # Ping
        ping_color = telemetry.get_ping_color()
        self.screen.blit(
            self.font_medium.render(
                f"PING: {telemetry.current_rtt:>8.1f} ms", True, ping_color),
            (x, y),
        )
        self.screen.blit(
            self.font_medium.render(f"FPS: {fps:>5.0f}", True, COLOR_TEXT),
            (x + 230, y),
        )
        y += 22

        # AVG + Jitter
        self.screen.blit(
            self.font_medium.render(
                f"AVG:  {telemetry.avg_rtt:>8.1f} ms", True, COLOR_TEXT),
            (x, y),
        )
        self.screen.blit(
            self.font_medium.render(
                f"JITTER:{telemetry.jitter:>5.1f}ms", True, COLOR_TEXT),
            (x + 230, y),
        )
        y += 22

        # Min / Max
        min_val = telemetry.min_rtt if telemetry.min_rtt != float("inf") else 0
        self.screen.blit(
            self.font_medium.render(
                f"MIN:  {min_val:>8.1f} ms", True, COLOR_PING_GOOD),
            (x, y),
        )
        self.screen.blit(
            self.font_medium.render(
                f"MAX:{telemetry.max_rtt:>7.1f}ms", True, COLOR_PING_BAD),
            (x + 230, y),
        )
        y += 22

        # Server + Packets
        self.screen.blit(
            self.font_medium.render(
                f"SERVER: {environment.upper()}", True, (100, 181, 246)),
            (x, y),
        )
        self.screen.blit(
            self.font_medium.render(
                f"PKT:{telemetry.packets_sent}/{telemetry.packets_received}",
                True, COLOR_TEXT),
            (x + 230, y),
        )
        y += 26

        # === THÔNG TIN TỐI ƯU ===
        # Protocol
        proto_color = (0, 230, 118) if protocol == "UDP" else (255, 193, 7)
        self.screen.blit(
            self.font_medium.render(
                f"PROTOCOL: {protocol}", True, proto_color),
            (x, y),
        )
        y += 22

        # Prediction
        pred_text = "BAT" if prediction_on else "TAT"
        pred_color = COLOR_PING_GOOD if prediction_on else COLOR_PING_BAD
        self.screen.blit(
            self.font_medium.render(
                f"PREDICTION: {pred_text}", True, pred_color),
            (x, y),
        )
        # Correction count
        self.screen.blit(
            self.font_medium.render(
                f"FIXES:{telemetry.prediction_corrections}",
                True, (200, 200, 200)),
            (x + 230, y),
        )
        y += 22

        # Interpolation
        self.screen.blit(
            self.font_medium.render(
                "INTERPOLATION: BAT", True, COLOR_PING_GOOD),
            (x, y),
        )
        y += 26

        # Trạng thái kết nối
        if connected:
            self.screen.blit(
                self.font_medium.render("● KET NOI", True, COLOR_PING_GOOD),
                (x, y),
            )
        else:
            self.screen.blit(
                self.font_medium.render("○ MAT KET NOI", True, COLOR_PING_BAD),
                (x, y),
            )

    def draw_instructions(self):
        instructions = [
            "DIEU KHIEN: Phim mui ten hoac W/A/S/D",
            "P: Bat/Tat Prediction | ESC: Thoat",
        ]
        y = WINDOW_HEIGHT - 50
        for text in instructions:
            self.screen.blit(
                self.font_small.render(text, True, (150, 150, 150)),
                (15, y),
            )
            y += 18


# ============================================================================
#   GAME CLIENT TỐI ƯU (OPTIMIZED GAME CLIENT)
# ============================================================================

class OptimizedGameClient:
    """
    Client game tích hợp đầy đủ tối ưu hóa.

    Luồng hoạt động mỗi frame:
    ┌──────────────────────────────────────────────────────────────┐
    │ 1. Đọc input từ bàn phím                                    │
    │ 2. Client-Side Prediction: di chuyển xe ngay                │
    │ 3. Gửi input lên server                                     │
    │ 4. Xử lý messages từ server:                                │
    │    a. ACK → Reconciliation (hòa giải prediction)            │
    │    b. State → Entity Interpolation cho xe khác              │
    │ 5. Render:                                                   │
    │    - Xe mình: vị trí predicted (phản hồi ngay)              │
    │    - Xe khác: vị trí interpolated (mượt mà)                 │
    │ 6. Ghi log RTT                                               │
    └──────────────────────────────────────────────────────────────┘
    """

    def __init__(self, host: str, port: int, environment: str,
                 use_udp: bool = False):
        self.host = host
        self.port = port
        self.environment = environment
        self.use_udp = use_udp

        # Game state
        self.my_client_id = ""
        self.players = {}
        self.running = True
        self.prediction_enabled = True

        # === TỐI ƯU 1: Client-Side Prediction ===
        self.predictor: Optional[ClientSidePredictor] = None

        # === TỐI ƯU 2: Entity Interpolation ===
        # Dictionary: client_id → EntityInterpolator
        self.interpolators: Dict[str, EntityInterpolator] = {}

        # Vị trí server (authoritative) cho ghost rendering
        self.server_position = {"x": 0, "y": 0}

        # Modules
        if use_udp:
            self.udp_client = UDPClient(host, port)
            self.network = None
            self.protocol = "UDP"
        else:
            self.network = TCPNetworkManager(host, port)
            self.udp_client = None
            self.protocol = "TCP"

        self.telemetry = Telemetry()
        self.logger = LatencyLogger("latency_log.csv", environment)

        # Pygame
        self.screen = None
        self.clock = None
        self.renderer = None

    def init_pygame(self):
        pygame.init()
        self.screen = pygame.display.set_mode((WINDOW_WIDTH, WINDOW_HEIGHT))
        pygame.display.set_caption(
            f"Game Dua Xe 2D [TOI UU] | {self.protocol} | {self.environment.upper()}"
        )
        self.clock = pygame.time.Clock()
        self.renderer = OptimizedRenderer(self.screen)

    def get_input(self) -> dict:
        keys = pygame.key.get_pressed()
        return {
            "up": keys[pygame.K_UP] or keys[pygame.K_w],
            "down": keys[pygame.K_DOWN] or keys[pygame.K_s],
            "left": keys[pygame.K_LEFT] or keys[pygame.K_a],
            "right": keys[pygame.K_RIGHT] or keys[pygame.K_d],
        }

    def connect(self) -> bool:
        """Kết nối với server (TCP hoặc UDP)."""
        if self.use_udp:
            return self.udp_client.connect()
        else:
            if not self.network.connect():
                return False
            self.network.start_receiver_thread()
            return True

    def send_input_to_server(self, inputs: dict) -> int:
        """Gửi input và trả về seq number."""
        if self.use_udp:
            self.udp_client.send_input(inputs)
            self.udp_client.seq  # Return current seq
            return self.udp_client.seq
        else:
            return self.network.send_input(inputs)

    def get_server_messages(self) -> list:
        """Nhận messages từ server."""
        if self.use_udp:
            return self.udp_client.receive()
        else:
            return self.network.get_pending_messages()

    def is_connected(self) -> bool:
        if self.use_udp:
            return self.udp_client.connected
        return self.network.connected

    def process_messages(self):
        """
        Xử lý messages từ server với logic tối ưu.

        === LUỒNG XỬ LÝ CHI TIẾT ===

        Khi nhận ACK (type="ack"):
            1. Tính RTT = now - client_timestamp
            2. Ghi log RTT vào CSV
            3. Cập nhật telemetry

        Khi nhận State Update (type="state_update"):
            1. Lấy vị trí server cho xe mình
            2. RECONCILIATION: So sánh & sửa prediction
            3. Lưu vị trí vào Interpolator cho xe khác
            4. Cập nhật danh sách players
        """
        messages = self.get_server_messages()

        for msg in messages:
            msg_type = msg.get("type")

            if msg_type == "init":
                self.my_client_id = msg["client_id"]
                player = msg.get("player", {})
                # Khởi tạo Predictor với vị trí spawn
                self.predictor = ClientSidePredictor(
                    x=player.get("x", 200),
                    y=player.get("y", 300),
                    speed=CAR_SPEED,
                    map_width=WINDOW_WIDTH,
                    map_height=WINDOW_HEIGHT,
                    car_width=CAR_WIDTH,
                    car_height=CAR_HEIGHT,
                )
                print(f"[GAME] Da vao game: {self.my_client_id}")

            elif msg_type == "ack":
                # === TÍNH RTT ===
                client_ts = msg.get("client_timestamp", 0)
                if client_ts > 0:
                    rtt_ms = (time.time() - client_ts) * 1000
                    server_process_ms = msg.get("server_process_time", 0) * 1000
                    self.telemetry.update_rtt(rtt_ms)
                    self.logger.log(rtt_ms, server_process_ms,
                                    msg.get("seq", 0))

            elif msg_type == "state_update":
                server_players = msg.get("players", {})

                # === RECONCILIATION cho xe của mình ===
                if self.my_client_id in server_players and self.predictor:
                    my_server_data = server_players[self.my_client_id]
                    self.server_position = {
                        "x": my_server_data["x"],
                        "y": my_server_data["y"],
                    }

                    if self.prediction_enabled:
                        # Hòa giải: Reset về vị trí server + re-apply pending
                        # ──────────────────────────────────────────────────
                        # Đây là bước quan trọng nhất của prediction.
                        # Server state là "sự thật", client phải tuân theo.
                        # Nhưng ta cũng phải tính lại vị trí cho các input
                        # mà server chưa xử lý (pending inputs).
                        # ──────────────────────────────────────────────────
                        old_px, old_py = self.predictor.get_position()
                        self.predictor.reconcile(
                            my_server_data["x"],
                            my_server_data["y"],
                            0,  # Dùng seq=0 vì server chưa gửi seq trong state
                        )
                        # Kiểm tra xem prediction có bị sửa không
                        new_px, new_py = self.predictor.get_position()
                        if abs(old_px - new_px) > 1 or abs(old_py - new_py) > 1:
                            self.telemetry.prediction_corrections += 1

                # === INTERPOLATION cho xe người khác ===
                current_time = time.time()
                for cid, pdata in server_players.items():
                    if cid == self.my_client_id:
                        continue  # Bỏ qua xe mình
                    # Tạo interpolator nếu chưa có
                    if cid not in self.interpolators:
                        self.interpolators[cid] = EntityInterpolator(
                            interpolation_delay=0.1,
                        )
                    # Thêm snapshot vào buffer
                    self.interpolators[cid].add_snapshot(
                        current_time,
                        pdata["x"],
                        pdata["y"],
                    )

                self.players = server_players

    def run(self):
        """Vòng lặp game chính (tối ưu)."""
        self.init_pygame()

        if not self.connect():
            print("[LOI] Khong the ket noi server.")
            pygame.quit()
            return

        self.logger.open()

        # Chờ init
        init_timeout = time.time() + 5.0
        while time.time() < init_timeout and not self.my_client_id:
            self.process_messages()
            time.sleep(0.01)

        if not self.my_client_id:
            print("[LOI] Khong nhan duoc phan hoi khoi tao.")
            self.cleanup()
            return

        print(f"[GAME] Bat dau! Protocol: {self.protocol}")
        print(f"[GAME] Moi truong: {self.environment.upper()}")
        print("[GAME] P: Bat/Tat Prediction | ESC: Thoat")

        # === VÒNG LẶP CHÍNH ===
        while self.running:
            # 1. Event handling
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    self.running = False
                elif event.type == pygame.KEYDOWN:
                    if event.key == pygame.K_ESCAPE:
                        self.running = False
                    elif event.key == pygame.K_p:
                        # Toggle Client-Side Prediction
                        self.prediction_enabled = not self.prediction_enabled
                        status = "BAT" if self.prediction_enabled else "TAT"
                        print(f"[GAME] Prediction: {status}")

            if not self.is_connected():
                self.running = False
                break

            # 2. Đọc input
            inputs = self.get_input()
            has_input = any(inputs.values())

            if has_input:
                # === TỐI ƯU 1: CLIENT-SIDE PREDICTION ===
                # ─────────────────────────────────────────
                # Áp dụng input NGAY LẬP TỨC trên client
                # TRƯỚC KHI gửi lên server.
                # → Người chơi thấy xe phản hồi ngay (0ms delay)
                # ─────────────────────────────────────────
                if self.prediction_enabled and self.predictor:
                    seq = self.telemetry.packets_sent + 1
                    self.predictor.predict(inputs, seq)

                # Gửi input lên server
                self.send_input_to_server(inputs)
                self.telemetry.packets_sent += 1

            # 3. Xử lý messages từ server
            self.process_messages()

            # 4. Render
            fps = self.clock.get_fps()
            self.renderer.draw_track()

            # 4a. Vẽ xe khác (dùng Interpolation)
            current_time = time.time()
            for cid, pdata in self.players.items():
                if cid == self.my_client_id:
                    continue

                color = tuple(pdata.get("color", [128, 128, 128]))
                name = pdata.get("name", cid)

                # === TỐI ƯU 2: ENTITY INTERPOLATION ===
                # ─────────────────────────────────────────
                # Thay vì hiển thị vị trí mới nhất (gây nhảy cóc),
                # nội suy giữa 2 vị trí gần nhất → chuyển động mượt
                # ─────────────────────────────────────────
                if cid in self.interpolators:
                    interp_pos = self.interpolators[cid].get_interpolated_position(
                        current_time,
                    )
                    if interp_pos:
                        draw_x, draw_y = interp_pos
                    else:
                        draw_x, draw_y = pdata["x"], pdata["y"]
                else:
                    draw_x, draw_y = pdata["x"], pdata["y"]

                self.renderer.draw_car(draw_x, draw_y, color, name)

            # 4b. Vẽ xe mình (dùng Prediction)
            if self.my_client_id in self.players:
                my_data = self.players[self.my_client_id]
                color = tuple(my_data.get("color", [255, 0, 0]))
                name = my_data.get("name", "Me")

                if self.prediction_enabled and self.predictor:
                    # Dùng vị trí PREDICTED (phản hồi ngay)
                    px, py = self.predictor.get_position()
                    # Hiển thị ghost ở vị trí server
                    self.renderer.draw_car(
                        px, py, color, name, is_self=True,
                        ghost_x=self.server_position["x"],
                        ghost_y=self.server_position["y"],
                    )
                else:
                    # Không prediction → dùng vị trí server (lag)
                    self.renderer.draw_car(
                        my_data["x"], my_data["y"],
                        color, name, is_self=True,
                    )

            # 4c. HUD
            self.renderer.draw_hud(
                self.telemetry, fps, self.environment,
                self.is_connected(), self.protocol,
                self.prediction_enabled,
            )
            self.renderer.draw_instructions()

            # 5. Update
            pygame.display.flip()
            self.clock.tick(FPS_TARGET)

        self.cleanup()

    def cleanup(self):
        print("\n[GAME] Dang thoat...")
        if self.network:
            self.network.close()
        if self.udp_client:
            self.udp_client.close()
        self.logger.close()
        pygame.quit()
        print("[GAME] Da thoat. Du lieu latency da luu vao latency_log.csv")


# ============================================================================
#   ENTRY POINT
# ============================================================================

def main():
    parser = argparse.ArgumentParser(
        description="Client Game Dua Xe 2D - Phien Ban Toi Uu"
    )
    parser.add_argument("--host", type=str, default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5555)
    parser.add_argument("--env", type=str, default="localhost",
                        choices=["localhost", "singapore", "us"])
    parser.add_argument("--udp", action="store_true",
                        help="Su dung UDP thay vi TCP")

    args = parser.parse_args()

    # Nếu dùng UDP, port mặc định là 5556
    port = args.port
    if args.udp and args.port == 5555:
        port = 5556

    client = OptimizedGameClient(
        host=args.host,
        port=port,
        environment=args.env,
        use_udp=args.udp,
    )

    try:
        client.run()
    except KeyboardInterrupt:
        client.cleanup()


if __name__ == "__main__":
    main()
