"""
=============================================================================
  CLIENT.PY - Client Game Đua Xe 2D với Pygame
=============================================================================
  Mô tả:
    Client kết nối đến server, gửi input điều khiển liên tục,
    nhận trạng thái game từ server, và render đồ họa 2D bằng Pygame.

  Tính năng chính:
    1. Giao diện đồ họa 2D (top-down racing) với Pygame
    2. Gửi input 60 lần/giây (tick rate = 60)
    3. Hiển thị telemetry (Ping  RTT, FPS, Server Location)
    4. Ghi log độ trễ vào file CSV để phân tích

  Luồng hoạt động (Network Flow):
    ┌─────────┐                    ┌─────────┐
    │ CLIENT  │ ── input+ts ────→  │ SERVER  │
    │         │ ←── ack+state ──── │         │
    └─────────┘                    └─────────┘

    RTT = thời_điểm_nhận_ack - timestamp_gửi_input
    Giá trị RTT được ghi log liên tục vào latency_log.csv

  Cách chạy:
    python client.py [--host <ip>] [--port <cổng>] [--env <tên_vùng>]
    Ví dụ: python client.py --host 127.0.0.1 --port 5555 --env singapore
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
import sys
from collections import deque
from typing import Optional

# ============================================================================
#   CẤU HÌNH CLIENT (CLIENT CONFIG)
# ============================================================================
TICK_RATE = 60            # Số lần gửi input/giây (tần suất gửi)
FPS_TARGET = 60           # FPS mục tiêu render
WINDOW_WIDTH = 1200       # Chiều rộng cửa sổ (khớp với map server)
WINDOW_HEIGHT = 800       # Chiều cao cửa sổ

# ============================================================================
#   MÀU SẮC GIAO DIỆN (UI COLORS)
# ============================================================================
COLOR_BG = (34, 40, 49)           # Nền chính (xám đậm)
COLOR_TRACK = (55, 65, 75)        # Màu đường đua
COLOR_TRACK_LINE = (200, 200, 200) # Vạch kẻ đường
COLOR_TEXT = (238, 238, 238)       # Chữ chính (trắng nhạt)
COLOR_PING_GOOD = (0, 230, 118)   # Ping tốt <50ms (xanh lá)
COLOR_PING_MED = (255, 193, 7)    # Ping trung bình <150ms (vàng)
COLOR_PING_BAD = (244, 67, 54)    # Ping xấu >150ms (đỏ)
COLOR_HUD_BG = (0, 0, 0, 160)     # Nền HUD (bán trong suốt)
COLOR_BORDER = (100, 100, 100)    # Viền đường đua
COLOR_FINISH = (255, 215, 0)      # Vạch đích (vàng gold)
COLOR_GRASS = (46, 125, 50)       # Cỏ xanh

# ============================================================================
#   QUẢN LÝ KẾT NỐI MẠNG (NETWORK MANAGER)
# ============================================================================


class NetworkManager:
    """
    Quản lý kết nối TCP với server.

    Giao thức (Wire Protocol):
        [4 bytes big-endian length][JSON UTF-8 payload]

    Threading Model:
        - Thread chính: Pygame render + gửi input
        - Thread phụ (receiver): Liên tục đọc response từ server

    Lý do dùng thread riêng để nhận:
        Socket TCP là blocking I/O. Nếu đọc trên main thread,
        game loop sẽ bị block mỗi khi chờ server response.
        Thread receiver giải quyết vấn đề này bằng cách đọc
        liên tục và đẩy kết quả vào queue (deque).
    """

    def __init__(self, host: str, port: int):
        self.host = host
        self.port = port
        self.sock: Optional[socket.socket] = None
        self.connected = False
        self.running = True

        # Queue chứa messages nhận được từ server
        # maxlen=100 để tránh tràn bộ nhớ nếu client xử lý chậm
        self.recv_queue = deque(maxlen=100)

        # Biến sequence number để đánh dấu thứ tự gói tin
        self.seq_counter = 0

        # Lock để thread-safe khi gửi dữ liệu
        self._send_lock = threading.Lock()

    def connect(self) -> bool:
        """Kết nối TCP đến server. Trả về True nếu thành công."""
        try:
            self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            # Tắt Nagle's algorithm để giảm độ trễ gửi gói nhỏ
            # ──────────────────────────────────────────────────
            # Nagle's algorithm gom các gói nhỏ thành gói lớn
            # trước khi gửi, giúp giảm overhead nhưng TĂNG ĐỘ TRỄ.
            # Trong game thời gian thực, ta cần gửi ngay lập tức.
            # TCP_NODELAY = True → gửi ngay, không buffer.
            # ──────────────────────────────────────────────────
            self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            self.sock.settimeout(5.0)
            self.sock.connect((self.host, self.port))
            self.sock.settimeout(None)
            self.connected = True
            print(f"[KẾT NỐI] Đã kết nối server {self.host}:{self.port}")
            return True
        except (socket.error, OSError) as e:
            print(f"[LỖI] Không thể kết nối: {e}")
            return False

    def send_message(self, data: dict):
        """
        Gửi message đến server (thread-safe với lock).

        Giao thức:
            [4 bytes length (big-endian)] + [JSON payload (UTF-8)]
        """
        if not self.connected or self.sock is None:
            return
        try:
            payload = json.dumps(data).encode("utf-8")
            header = struct.pack(">I", len(payload))
            with self._send_lock:
                self.sock.sendall(header + payload)
        except (socket.error, OSError):
            self.connected = False

    def _recv_exact(self, n: int) -> Optional[bytes]:
        """Đọc chính xác n bytes từ socket."""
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
        """Nhận 1 message từ server (blocking)."""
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
        """
        Khởi chạy thread nhận dữ liệu từ server.

        Thread này chạy liên tục, đọc message từ socket
        và đẩy vào recv_queue để main thread xử lý.
        """
        def receiver_loop():
            while self.running and self.connected:
                msg = self.recv_message()
                if msg is None:
                    self.connected = False
                    break
                self.recv_queue.append(msg)

        thread = threading.Thread(target=receiver_loop, daemon=True)
        thread.start()

    def send_input(self, keys_pressed: dict):
        """
        Gửi input điều khiển kèm metadata cho tính RTT.

        Payload:
        {
            "type": "input",
            "up": bool, "down": bool, "left": bool, "right": bool,
            "seq": int,          # Sequence number
            "timestamp": float   # Thời điểm gửi (epoch seconds)
        }
        """
        self.seq_counter += 1
        msg = {
            "type": "input",
            "seq": self.seq_counter,
            "timestamp": time.time(),
            **keys_pressed,
        }
        self.send_message(msg)

    def get_pending_messages(self) -> list:
        """Lấy tất cả messages đang chờ trong queue."""
        messages = []
        while self.recv_queue:
            messages.append(self.recv_queue.popleft())
        return messages

    def close(self):
        """Đóng kết nối."""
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
    """
    Ghi log RTT vào file CSV để phân tích sau.

    File CSV có cấu trúc:
        timestamp, rtt_ms, server_process_ms, environment, seq
        1703123456.789, 42.5, 0.3, singapore, 1
        ...

    Giải thích các cột:
        - timestamp: Thời điểm ghi log (epoch seconds)
        - rtt_ms: Round Trip Time tính bằng milliseconds
        - server_process_ms: Thời gian xử lý trên server (ms)
        - environment: Tên vùng giả lập (localhost/singapore/us)
        - seq: Sequence number của gói tin
    """

    def __init__(self, filename: str = "latency_log.csv", environment: str = "localhost"):
        self.filename = filename
        self.environment = environment
        self.file = None
        self.writer = None

    def open(self):
        """Mở file CSV, tạo header nếu file mới."""
        # Kiểm tra file đã tồn tại chưa (để quyết định ghi header)
        file_exists = os.path.exists(self.filename) and os.path.getsize(self.filename) > 0
        self.file = open(self.filename, "a", newline="", encoding="utf-8")
        self.writer = csv.writer(self.file)

        if not file_exists:
            self.writer.writerow([
                "timestamp", "rtt_ms", "server_process_ms",
                "environment", "seq"
            ])
            self.file.flush()

    def log(self, rtt_ms: float, server_process_ms: float, seq: int):
        """Ghi 1 dòng log."""
        if self.writer:
            self.writer.writerow([
                f"{time.time():.6f}",
                f"{rtt_ms:.3f}",
                f"{server_process_ms:.3f}",
                self.environment,
                seq,
            ])
            self.file.flush()

    def close(self):
        """Đóng file."""
        if self.file:
            self.file.close()
            self.file = None
            self.writer = None


# ============================================================================
#   THEO DÕI HIỆU NĂNG (TELEMETRY / PERFORMANCE TRACKER)
# ============================================================================

class Telemetry:
    """
    Theo dõi và tính toán các chỉ số hiệu năng mạng.

    Các chỉ số:
        - RTT hiện tại (current ping)
        - RTT trung bình (moving average)
        - Jitter (biến thiên độ trễ = độ lệch chuẩn)
        - FPS thực tế
        - Tổng số gói đã gửi/nhận
    """

    def __init__(self, window_size: int = 60):
        # Lưu N giá trị RTT gần nhất để tính trung bình trượt
        self.rtt_window = deque(maxlen=window_size)
        self.current_rtt = 0.0
        self.avg_rtt = 0.0
        self.jitter = 0.0
        self.min_rtt = float("inf")
        self.max_rtt = 0.0
        self.packets_sent = 0
        self.packets_received = 0

    def update_rtt(self, rtt_ms: float):
        """Cập nhật RTT mới và tính lại các chỉ số."""
        self.current_rtt = rtt_ms
        self.rtt_window.append(rtt_ms)
        self.packets_received += 1

        # Cập nhật min/max
        self.min_rtt = min(self.min_rtt, rtt_ms)
        self.max_rtt = max(self.max_rtt, rtt_ms)

        # Tính RTT trung bình (Moving Average)
        # ────────────────────────────────────
        # Trung bình trượt (sliding window average) giúp
        # làm mượt giá trị hiển thị, tránh nhảy số liên tục.
        # Chỉ dùng N mẫu gần nhất (window_size).
        if self.rtt_window:
            self.avg_rtt = sum(self.rtt_window) / len(self.rtt_window)

        # Tính Jitter (độ biến thiên độ trễ)
        # ──────────────────────────────────
        # Jitter = Độ lệch chuẩn (Standard Deviation) của RTT
        # Jitter cao → mạng không ổn định → game giật lag
        # Công thức: σ = sqrt(Σ(xi - μ)² / N)
        if len(self.rtt_window) > 1:
            mean = self.avg_rtt
            variance = sum((x - mean) ** 2 for x in self.rtt_window)
            self.jitter = (variance / len(self.rtt_window)) ** 0.5

    def increment_sent(self):
        """Tăng bộ đếm gói đã gửi."""
        self.packets_sent += 1

    def get_ping_color(self) -> tuple:
        """Trả về màu tương ứng với chất lượng ping."""
        if self.current_rtt < 50:
            return COLOR_PING_GOOD
        elif self.current_rtt < 150:
            return COLOR_PING_MED
        else:
            return COLOR_PING_BAD


# ============================================================================
#   RENDERER - VẼ ĐỒ HỌA GAME (GAME RENDERER)
# ============================================================================

class GameRenderer:
    """
    Vẽ toàn bộ giao diện game bao gồm:
        1. Đường đua (track) top-down
        2. Các xe (cars) dưới dạng hình chữ nhật màu
        3. HUD hiển thị telemetry (ping, FPS, stats)
        4. Thanh trạng thái kết nối
    """

    def __init__(self, screen: pygame.Surface):
        self.screen = screen
        self.font_large = pygame.font.SysFont("consolas", 24, bold=True)
        self.font_medium = pygame.font.SysFont("consolas", 18)
        self.font_small = pygame.font.SysFont("consolas", 14)

    def draw_track(self):
        """
        Vẽ đường đua top-down.

        Bố cục đường đua:
            - Nền cỏ xanh (lớp dưới cùng)
            - Đường đua xám (hình chữ nhật lớn)
            - Đảo giữa (oval/hình chữ nhật bo góc)
            - Vạch kẻ đường (đường đứt nét)
            - Vạch xuất phát/đích (checkered pattern)
        """
        # Nền cỏ
        self.screen.fill(COLOR_GRASS)

        # Đường đua chính (outer track)
        track_rect = pygame.Rect(80, 80, WINDOW_WIDTH - 160, WINDOW_HEIGHT - 160)
        pygame.draw.rect(self.screen, COLOR_TRACK, track_rect)
        pygame.draw.rect(self.screen, COLOR_BORDER, track_rect, 3)

        # Đảo giữa (inner island)
        island_rect = pygame.Rect(250, 220, WINDOW_WIDTH - 500, WINDOW_HEIGHT - 440)
        pygame.draw.rect(self.screen, COLOR_GRASS, island_rect)
        pygame.draw.rect(self.screen, COLOR_BORDER, island_rect, 3)

        # Vạch kẻ đường (đường cong giữa) - vẽ bằng các đoạn đứt nét
        mid_rect = pygame.Rect(165, 150, WINDOW_WIDTH - 330, WINDOW_HEIGHT - 300)
        # Vẽ đường nét đứt ở giữa track
        dash_length = 30
        gap_length = 20
        # Đường trên
        x = mid_rect.left
        while x < mid_rect.right:
            end_x = min(x + dash_length, mid_rect.right)
            pygame.draw.line(self.screen, COLOR_TRACK_LINE,
                             (x, mid_rect.top), (end_x, mid_rect.top), 2)
            x += dash_length + gap_length
        # Đường dưới
        x = mid_rect.left
        while x < mid_rect.right:
            end_x = min(x + dash_length, mid_rect.right)
            pygame.draw.line(self.screen, COLOR_TRACK_LINE,
                             (x, mid_rect.bottom), (end_x, mid_rect.bottom), 2)
            x += dash_length + gap_length
        # Đường trái
        y = mid_rect.top
        while y < mid_rect.bottom:
            end_y = min(y + dash_length, mid_rect.bottom)
            pygame.draw.line(self.screen, COLOR_TRACK_LINE,
                             (mid_rect.left, y), (mid_rect.left, end_y), 2)
            y += dash_length + gap_length
        # Đường phải
        y = mid_rect.top
        while y < mid_rect.bottom:
            end_y = min(y + dash_length, mid_rect.bottom)
            pygame.draw.line(self.screen, COLOR_TRACK_LINE,
                             (mid_rect.right, y), (mid_rect.right, end_y), 2)
            y += dash_length + gap_length

        # Vạch xuất phát / Đích (Finish Line)
        finish_x = 150
        for i in range(12):
            for j in range(2):
                color = (255, 255, 255) if (i + j) % 2 == 0 else (0, 0, 0)
                rect = pygame.Rect(finish_x + j * 15, 80 + i * 12, 15, 12)
                pygame.draw.rect(self.screen, color, rect)

    def draw_cars(self, players: dict, my_client_id: str):
        """
        Vẽ tất cả xe trên bản đồ.

        Mỗi xe = hình chữ nhật có màu + tên người chơi phía trên.
        Xe của người chơi hiện tại có viền sáng hơn.
        """
        for cid, player in players.items():
            x = int(player["x"])
            y = int(player["y"])
            color = tuple(player["color"])
            car_w, car_h = 40, 25

            # Vẽ bóng xe (shadow effect)
            shadow_rect = pygame.Rect(x + 3, y + 3, car_w, car_h)
            pygame.draw.rect(self.screen, (20, 20, 20), shadow_rect)

            # Vẽ thân xe
            car_rect = pygame.Rect(x, y, car_w, car_h)
            pygame.draw.rect(self.screen, color, car_rect)

            # Viền xe (highlight cho xe của mình)
            if cid == my_client_id:
                pygame.draw.rect(self.screen, (255, 255, 255), car_rect, 3)
            else:
                pygame.draw.rect(self.screen, (50, 50, 50), car_rect, 1)

            # Kính chắn gió (windshield) - chi tiết nhỏ
            windshield = pygame.Rect(x + car_w - 10, y + 4, 8, car_h - 8)
            windshield_color = (
                min(255, color[0] + 60),
                min(255, color[1] + 60),
                min(255, color[2] + 60),
            )
            pygame.draw.rect(self.screen, windshield_color, windshield)

            # Tên người chơi phía trên xe
            name = player.get("name", cid)
            name_surf = self.font_small.render(name, True, COLOR_TEXT)
            name_rect = name_surf.get_rect(centerx=x + car_w // 2, bottom=y - 5)
            self.screen.blit(name_surf, name_rect)

    def draw_hud(self, telemetry: Telemetry, fps: float,
                 environment: str, connected: bool):
        """
        Vẽ HUD (Heads-Up Display) hiển thị thông số mạng.

        Bố cục HUD:
        ┌─────────────────────────────────────┐
        │ 🏎️ GAME ĐUA XE 2D - ĐO LATENCY    │
        │                                      │
        │  PING:  42.5 ms     FPS: 60         │
        │  AVG:   45.2 ms     JITTER: 3.1 ms  │
        │  MIN:   38.0 ms     MAX: 58.0 ms    │
        │  SERVER: SINGAPORE  PKTS: 1234/1230 │
        │  STATUS: ● KẾT NỐI                  │
        └─────────────────────────────────────┘
        """
        # Nền HUD bán trong suốt
        hud_surface = pygame.Surface((340, 240), pygame.SRCALPHA)
        hud_surface.fill((0, 0, 0, 180))
        self.screen.blit(hud_surface, (10, 10))

        # Viền HUD
        pygame.draw.rect(self.screen, (80, 80, 80), (10, 10, 340, 240), 2)

        x_start = 20
        y_pos = 18

        # Tiêu đề
        title = self.font_large.render("GAME ĐUA XE 2D", True, COLOR_FINISH)
        self.screen.blit(title, (x_start, y_pos))
        y_pos += 32

        # Ping hiện tại (màu theo chất lượng)
        ping_color = telemetry.get_ping_color()
        ping_text = f"PING: {telemetry.current_rtt:>8.1f} ms"
        self.screen.blit(
            self.font_medium.render(ping_text, True, ping_color),
            (x_start, y_pos),
        )
        # FPS
        fps_text = f"FPS: {fps:>5.0f}"
        self.screen.blit(
            self.font_medium.render(fps_text, True, COLOR_TEXT),
            (x_start + 200, y_pos),
        )
        y_pos += 24

        # Ping trung bình
        avg_text = f"AVG:  {telemetry.avg_rtt:>8.1f} ms"
        self.screen.blit(
            self.font_medium.render(avg_text, True, COLOR_TEXT),
            (x_start, y_pos),
        )
        # Jitter
        jitter_text = f"JITTER:{telemetry.jitter:>5.1f}ms"
        self.screen.blit(
            self.font_medium.render(jitter_text, True, COLOR_TEXT),
            (x_start + 200, y_pos),
        )
        y_pos += 24

        # Min / Max
        min_val = telemetry.min_rtt if telemetry.min_rtt != float("inf") else 0
        min_text = f"MIN:  {min_val:>8.1f} ms"
        self.screen.blit(
            self.font_medium.render(min_text, True, COLOR_PING_GOOD),
            (x_start, y_pos),
        )
        max_text = f"MAX:{telemetry.max_rtt:>7.1f}ms"
        self.screen.blit(
            self.font_medium.render(max_text, True, COLOR_PING_BAD),
            (x_start + 200, y_pos),
        )
        y_pos += 24

        # Server location
        env_text = f"SERVER: {environment.upper()}"
        self.screen.blit(
            self.font_medium.render(env_text, True, (100, 181, 246)),
            (x_start, y_pos),
        )
        # Packets sent/received
        pkt_text = f"PKT:{telemetry.packets_sent}/{telemetry.packets_received}"
        self.screen.blit(
            self.font_medium.render(pkt_text, True, COLOR_TEXT),
            (x_start + 200, y_pos),
        )
        y_pos += 24

        # Trạng thái kết nối
        if connected:
            status_color = COLOR_PING_GOOD
            status_text = "TRANG THAI: KET NOI"
            indicator = "●"
        else:
            status_color = COLOR_PING_BAD
            status_text = "TRANG THAI: MAT KET NOI"
            indicator = "○"

        self.screen.blit(
            self.font_medium.render(f"{indicator} {status_text}", True, status_color),
            (x_start, y_pos),
        )

    def draw_instructions(self):
        """Vẽ hướng dẫn điều khiển ở góc dưới."""
        instructions = [
            "DIEU KHIEN: ↑↓←→ hoac W/A/S/D",
            "THOAT: ESC hoac dong cua so",
        ]
        y = WINDOW_HEIGHT - 50
        for text in instructions:
            surf = self.font_small.render(text, True, (150, 150, 150))
            self.screen.blit(surf, (15, y))
            y += 18


# ============================================================================
#   VÒNG LẶP GAME CHÍNH (MAIN GAME LOOP)
# ============================================================================

class GameClient:
    """
    Client game chính, điều phối tất cả module:
        - NetworkManager: Gửi/nhận dữ liệu mạng
        - Telemetry: Theo dõi hiệu năng
        - LatencyLogger: Ghi log CSV
        - GameRenderer: Vẽ đồ họa

    Game Loop Flow (mỗi frame):
        1. Xử lý event Pygame (input, quit)
        2. Đọc phím → tạo input dict
        3. Gửi input đến server (qua NetworkManager)
        4. Xử lý messages nhận được từ server
        5. Tính RTT từ ACK message
        6. Render đồ họa (track, cars, HUD)
        7. Giới hạn FPS
    """

    def __init__(self, host: str, port: int, environment: str):
        self.host = host
        self.port = port
        self.environment = environment

        # Trạng thái game
        self.my_client_id = ""
        self.players = {}
        self.running = True

        # Modules
        self.network = NetworkManager(host, port)
        self.telemetry = Telemetry()
        self.logger = LatencyLogger(
            filename="latency_log.csv",
            environment=environment,
        )

        # Pygame
        self.screen = None
        self.clock = None
        self.renderer = None

    def init_pygame(self):
        """Khởi tạo Pygame và tạo cửa sổ."""
        pygame.init()
        self.screen = pygame.display.set_mode((WINDOW_WIDTH, WINDOW_HEIGHT))
        pygame.display.set_caption(
            f"Game Đua Xe 2D - Đo Latency | Server: {self.environment.upper()}"
        )
        self.clock = pygame.time.Clock()
        self.renderer = GameRenderer(self.screen)

    def get_input(self) -> dict:
        """
        Đọc input từ bàn phím.

        Hỗ trợ 2 bộ phím:
            - Phím mũi tên (Arrow keys)
            - WASD (cho người chơi quen FPS)

        Trả về dict: {"up": bool, "down": bool, "left": bool, "right": bool}
        """
        keys = pygame.key.get_pressed()
        return {
            "up": keys[pygame.K_UP] or keys[pygame.K_w],
            "down": keys[pygame.K_DOWN] or keys[pygame.K_s],
            "left": keys[pygame.K_LEFT] or keys[pygame.K_a],
            "right": keys[pygame.K_RIGHT] or keys[pygame.K_d],
        }

    def process_server_messages(self):
        """
        Xử lý tất cả messages nhận được từ server.

        Các loại message:
            1. "init"         → Khởi tạo (nhận client_id, player info)
            2. "ack"          → Xác nhận input (dùng tính RTT)
            3. "state_update" → Trạng thái game mới nhất (vị trí tất cả xe)
        """
        messages = self.network.get_pending_messages()

        for msg in messages:
            msg_type = msg.get("type")

            if msg_type == "init":
                # ─── KHỞI TẠO ────────────────────────────
                # Server gửi thông tin ban đầu: ID, player data
                self.my_client_id = msg["client_id"]
                print(f"[GAME] Đã vào game: {msg['player']['name']}")
                print(f"[GAME] ID: {self.my_client_id}")
                print(f"[GAME] Bản đồ: {msg['map_size']}")

            elif msg_type == "ack":
                # ─── TÍNH RTT (Round Trip Time) ──────────
                # RTT = thời_điểm_hiện_tại - thời_điểm_client_gửi
                #
                # Minh họa timeline:
                #   t0 ──→ [client gửi] ──→ t1 [server nhận]
                #   t1 ──→ [server xử lý] ──→ t2 [server gửi ack]
                #   t2 ──→ [truyền mạng] ──→ t3 [client nhận ack]
                #
                #   RTT = t3 - t0 (bao gồm cả delay mạng 2 chiều
                #                  + thời gian xử lý server)
                # ─────────────────────────────────────────
                client_ts = msg.get("client_timestamp", 0)
                if client_ts > 0:
                    rtt_ms = (time.time() - client_ts) * 1000
                    server_process_ms = msg.get("server_process_time", 0) * 1000

                    # Cập nhật telemetry
                    self.telemetry.update_rtt(rtt_ms)

                    # Ghi log vào CSV
                    self.logger.log(rtt_ms, server_process_ms, msg.get("seq", 0))

            elif msg_type == "state_update":
                # ─── CẬP NHẬT TRẠNG THÁI GAME ───────────
                # Đây là mô hình "Authoritative Server":
                # Trạng thái từ server luôn là "sự thật"
                # Client cập nhật vị trí tất cả xe theo server
                # ─────────────────────────────────────────
                self.players = msg.get("players", {})

    def run(self):
        """
        Vòng lặp game chính.

        Tần suất: ~60 FPS (giới hạn bởi clock.tick)
        Mỗi frame thực hiện:
            1. Event handling (quit, input)
            2. Network send (input → server)
            3. Network receive (server → client)
            4. Render (vẽ mọi thứ lên màn hình)
        """
        # === Khởi tạo ===
        self.init_pygame()

        if not self.network.connect():
            print("[LỖI] Không thể kết nối server. Thoát.")
            pygame.quit()
            return

        self.logger.open()
        self.network.start_receiver_thread()

        # Chờ message init từ server (tối đa 5 giây)
        init_timeout = time.time() + 5.0
        while time.time() < init_timeout and not self.my_client_id:
            self.process_server_messages()
            time.sleep(0.01)

        if not self.my_client_id:
            print("[LỖI] Không nhận được phản hồi khởi tạo từ server.")
            self.cleanup()
            return

        print(f"[GAME] Bắt đầu game! Môi trường: {self.environment.upper()}")
        print("[GAME] Dùng phím mũi tên hoặc WASD để điều khiển.")

        # === Vòng lặp chính ===
        while self.running:
            # 1. Xử lý event Pygame
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    self.running = False
                elif event.type == pygame.KEYDOWN:
                    if event.key == pygame.K_ESCAPE:
                        self.running = False

            # Kiểm tra kết nối
            if not self.network.connected:
                self.running = False
                break

            # 2. Đọc input và gửi đến server
            inputs = self.get_input()
            # Chỉ gửi khi có phím được nhấn (tối ưu băng thông)
            if any(inputs.values()):
                self.network.send_input(inputs)
                self.telemetry.increment_sent()

            # 3. Xử lý messages từ server
            self.process_server_messages()

            # 4. Render
            fps = self.clock.get_fps()

            # 4a. Vẽ đường đua
            self.renderer.draw_track()

            # 4b. Vẽ các xe
            self.renderer.draw_cars(self.players, self.my_client_id)

            # 4c. Vẽ HUD telemetry
            self.renderer.draw_hud(
                self.telemetry, fps,
                self.environment,
                self.network.connected,
            )

            # 4d. Vẽ hướng dẫn
            self.renderer.draw_instructions()

            # 5. Cập nhật màn hình & giới hạn FPS
            pygame.display.flip()
            self.clock.tick(FPS_TARGET)

        # === Dọn dẹp ===
        self.cleanup()

    def cleanup(self):
        """Giải phóng tài nguyên khi thoát."""
        print("\n[GAME] Đang thoát...")
        self.network.close()
        self.logger.close()
        pygame.quit()
        print("[GAME] Đã thoát. Dữ liệu latency đã lưu vào latency_log.csv")


# ============================================================================
#   ĐIỂM KHỞI CHẠY (ENTRY POINT)
# ============================================================================

def main():
    """Hàm khởi chạy client với tham số dòng lệnh."""
    parser = argparse.ArgumentParser(
        description="Client Game Đua Xe 2D - Đo Lường Độ Trễ Mạng"
    )
    parser.add_argument(
        "--host", type=str, default="127.0.0.1",
        help="Địa chỉ IP server (mặc định: 127.0.0.1)"
    )
    parser.add_argument(
        "--port", type=int, default=5555,
        help="Cổng TCP server (mặc định: 5555)"
    )
    parser.add_argument(
        "--env", type=str, default="localhost",
        choices=["localhost", "singapore", "us"],
        help="Nhãn môi trường (ghi vào log CSV, mặc định: localhost)"
    )

    args = parser.parse_args()

    client = GameClient(
        host=args.host,
        port=args.port,
        environment=args.env,
    )

    try:
        client.run()
    except KeyboardInterrupt:
        client.cleanup()


if __name__ == "__main__":
    main()
