"""
=============================================================================
  GAME DEMO ĐUA XE 2D - GIAO DIỆN TKINTER
=============================================================================
  Mô tả:
    Game đua xe 2D hoàn chỉnh với giao diện đẹp sử dụng Tkinter Canvas.
    Tích hợp sẵn server nội bộ (in-process) để demo mà không cần
    chạy server riêng. Hỗ trợ mô phỏng độ trễ mạng và hiển thị
    telemetry trực tiếp trên giao diện.

  Tính năng:
    - Đường đua oval đẹp mắt  với cỏ, viền, vạch kẻ đường
    - Xe đua có hình dạng chi tiết (thân xe, kính, bánh)
    - AI đối thủ chạy tự động trên đường đua
    - Mô phỏng 3 vùng độ trễ: Localhost / Singapore / US
    - HUD telemetry: Ping, FPS, Jitter, Tốc độ
    - Hiệu ứng vệt khói, checkpoint, đếm vòng đua
    - Ghi log latency vào CSV để phân tích

  Cách chạy:
    python game_demo_tkinter.py
=============================================================================
"""

import tkinter as tk
from tkinter import ttk
import math
import time
import random
import threading
import csv
import os
import json
import struct
from collections import deque
from typing import List, Tuple, Optional

# ============================================================================
#   CẤU HÌNH GAME (GAME CONFIG)
# ============================================================================

# Kích thước cửa sổ
CANVAS_WIDTH = 1100
CANVAS_HEIGHT = 720

# Đường đua oval - các thông số hình học
TRACK_CENTER_X = CANVAS_WIDTH // 2
TRACK_CENTER_Y = CANVAS_HEIGHT // 2 + 10
TRACK_RX_OUTER = 470        # Bán kính ngang ngoài
TRACK_RY_OUTER = 280        # Bán kính dọc ngoài
TRACK_RX_INNER = 300        # Bán kính ngang trong
TRACK_RY_INNER = 130        # Bán kính dọc trong
TRACK_RX_MID = (TRACK_RX_OUTER + TRACK_RX_INNER) // 2  # Đường giữa
TRACK_RY_MID = (TRACK_RY_OUTER + TRACK_RY_INNER) // 2

# Xe
CAR_LENGTH = 36
CAR_WIDTH_HALF = 10
CAR_SPEED_BASE = 0.015       # Tốc độ cơ bản (radian/frame)

# Độ trễ mô phỏng
DELAY_PROFILES = {
    "Localhost (5ms)": 0.005,
    "Singapore (40ms)": 0.040,
    "US West (250ms)": 0.250,
}

# Màu sắc giao diện
COLORS = {
    "bg":           "#1a1a2e",    # Nền chính (xanh đen)
    "grass":        "#2d6a2e",    # Cỏ
    "grass_light":  "#3a8a3c",    # Cỏ nhạt (pattern)
    "track":        "#4a4a5a",    # Đường đua
    "track_edge":   "#f0f0f0",    # Viền đường
    "curb_red":     "#e74c3c",    # Lề đường đỏ
    "curb_white":   "#ecf0f1",    # Lề đường trắng
    "line_white":   "#ffffff",    # Vạch kẻ
    "line_yellow":  "#f1c40f",    # Vạch vàng
    "finish":       "#ffffff",    # Vạch đích
    "hud_bg":       "#0d1117",    # Nền HUD
    "hud_border":   "#30363d",    # Viền HUD
    "text_primary": "#e6edf3",    # Chữ chính
    "text_dim":     "#8b949e",    # Chữ mờ
    "ping_good":    "#3fb950",    # Ping tốt
    "ping_mid":     "#d29922",    # Ping trung bình
    "ping_bad":     "#f85149",    # Ping xấu
    "player_car":   "#e74c3c",    # Xe người chơi (đỏ)
    "ai1_car":      "#3498db",    # AI 1 (xanh dương)
    "ai2_car":      "#2ecc71",    # AI 2 (xanh lá)
    "ai3_car":      "#f39c12",    # AI 3 (vàng cam)
    "shadow":       "#111111",    # Bóng
}


# ============================================================================
#   MÔ PHỎNG SERVER NỘI BỘ (IN-PROCESS SERVER SIMULATOR)
# ============================================================================

class InProcessServer:
    """
    Server giả lập chạy trong cùng process.
    Mô phỏng độ trễ mạng bằng cách delay response.
    Ghi log RTT vào CSV giống server.py thật.
    """

    def __init__(self):
        self.delay = 0.005
        self.delay_name = "Localhost (5ms)"
        self.seq_counter = 0
        self.running = True

    def set_delay(self, profile_name: str):
        self.delay = DELAY_PROFILES.get(profile_name, 0.005)
        self.delay_name = profile_name

    def process_input(self, input_data: dict) -> dict:
        """
        Xử lý input và trả về ACK giả lập.
        Delay được mô phỏng bằng cách ghi nhận thời điểm gửi
        và so sánh khi hiển thị.
        """
        self.seq_counter += 1
        return {
            "type": "ack",
            "seq": self.seq_counter,
            "client_timestamp": input_data.get("timestamp", time.time()),
            "server_process_time": random.uniform(0.0001, 0.0005),
            "delay_applied": self.delay,
        }


# ============================================================================
#   GHI LOG (LATENCY LOGGER)
# ============================================================================

class LatencyLogger:
    """Ghi RTT vào latency_log.csv."""

    def __init__(self, filename="latency_log.csv", environment="localhost"):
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

    def set_environment(self, env: str):
        self.environment = env

    def close(self):
        if self.file:
            self.file.close()
            self.file = None


# ============================================================================
#   XE ĐUA (RACE CAR)
# ============================================================================

class RaceCar:
    """
    Đại diện cho 1 xe đua trên đường đua oval.

    Vị trí xe được xác định bằng góc (angle) trên ellipse.
    Tọa độ thực (x, y) được tính từ phương trình ellipse:
        x = cx + rx * cos(angle)
        y = cy + ry * sin(angle)
    """

    def __init__(self, name: str, color: str, angle: float = 0.0,
                 is_player: bool = False, speed_mult: float = 1.0,
                 lane_offset: float = 0.0):
        self.name = name
        self.color = color
        self.angle = angle          # Góc trên ellipse (radian)
        self.is_player = is_player
        self.speed_mult = speed_mult
        self.lane_offset = lane_offset  # Offset so với đường giữa

        self.speed = 0.0            # Tốc độ hiện tại
        self.lap = 0                # Số vòng
        self.lap_start_time = time.time()
        self.best_lap_time = float("inf")
        self.crossed_start = False

        # Vệt khói
        self.trail: deque = deque(maxlen=15)

        # AI wobble (dao động nhẹ cho tự nhiên)
        self.wobble_phase = random.uniform(0, math.pi * 2)
        self.wobble_speed = random.uniform(1.5, 3.0)

    def get_track_position(self) -> Tuple[float, float]:
        """Tính tọa độ (x, y) trên đường đua từ góc."""
        rx = TRACK_RX_MID + self.lane_offset
        ry = TRACK_RY_MID + self.lane_offset
        x = TRACK_CENTER_X + rx * math.cos(self.angle)
        y = TRACK_CENTER_Y + ry * math.sin(self.angle)
        return x, y

    def get_heading(self) -> float:
        """Tính góc hướng di chuyển (tiếp tuyến ellipse)."""
        rx = TRACK_RX_MID + self.lane_offset
        ry = TRACK_RY_MID + self.lane_offset
        dx = -rx * math.sin(self.angle)
        dy = ry * math.cos(self.angle)
        return math.atan2(dy, dx)

    def update_ai(self, dt: float):
        """Cập nhật xe AI - chạy tự động trên đường đua."""
        # Tốc độ AI có dao động nhẹ
        self.wobble_phase += self.wobble_speed * dt
        wobble = math.sin(self.wobble_phase) * 0.003
        self.speed = (CAR_SPEED_BASE * self.speed_mult + wobble)
        self.angle += self.speed
        self._check_lap()
        self._update_trail()

    def _check_lap(self):
        """Kiểm tra hoàn thành vòng đua."""
        # Vạch đích ở góc 0 (bên phải)
        a = self.angle % (2 * math.pi)
        if a > math.pi and not self.crossed_start:
            self.crossed_start = True
        if a < 0.1 and self.crossed_start:
            self.crossed_start = False
            self.lap += 1
            lap_time = time.time() - self.lap_start_time
            if lap_time < self.best_lap_time and self.lap > 1:
                self.best_lap_time = lap_time
            self.lap_start_time = time.time()

    def _update_trail(self):
        """Cập nhật vệt khói phía sau xe."""
        x, y = self.get_track_position()
        heading = self.get_heading()
        # Điểm khói ở phía sau xe
        trail_x = x - math.cos(heading) * CAR_LENGTH * 0.6
        trail_y = y - math.sin(heading) * CAR_LENGTH * 0.6
        self.trail.append((trail_x, trail_y, time.time()))


# ============================================================================
#   ỨNG DỤNG GAME CHÍNH (MAIN GAME APPLICATION)
# ============================================================================

class RacingGameApp:
    """
    Ứng dụng game đua xe 2D với Tkinter Canvas.

    Cấu trúc giao diện:
    ┌─────────────────────────────────────────────────────────────┐
    │  [Header Bar - Tiêu đề + Chọn Server + Nút Điều Khiển]     │
    ├─────────────────────────────────────────────────────────────┤
    │                                                              │
    │                    Canvas Game (1100x720)                    │
    │    ┌─────────┐                                               │
    │    │  HUD    │     Đường đua oval                            │
    │    │ Ping    │     + 4 xe đua                                │
    │    │ FPS     │     + Vạch kẻ đường                           │
    │    │ Speed   │     + Vạch đích                               │
    │    └─────────┘                                               │
    │                                                              │
    ├─────────────────────────────────────────────────────────────┤
    │  [Status Bar - Trạng thái + Hướng dẫn]                      │
    └─────────────────────────────────────────────────────────────┘
    """

    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("🏎️ Game Đua Xe 2D - Đo Lường Độ Trễ Mạng | Nguyễn Tùng Lâm")
        self.root.configure(bg=COLORS["bg"])
        self.root.resizable(False, False)

        # Trạng thái game
        self.running = False
        self.paused = False
        self.game_time = 0.0
        self.frame_count = 0
        self.fps = 0.0
        self.last_fps_time = time.time()
        self.last_update = time.time()

        # Server giả lập
        self.server = InProcessServer()
        self.logger = LatencyLogger()
        self.logger.open()

        # Telemetry
        self.rtt_history = deque(maxlen=120)
        self.current_rtt = 0.0
        self.avg_rtt = 0.0
        self.jitter = 0.0
        self.min_rtt = float("inf")
        self.max_rtt = 0.0
        self.packets_sent = 0
        self.packets_received = 0
        self.seq = 0

        # Input state
        self.keys = {"up": False, "down": False, "left": False, "right": False}

        # Tạo xe
        self._create_cars()

        # Xây dựng giao diện
        self._build_ui()

        # Bind phím
        self.root.bind("<KeyPress>", self._on_key_press)
        self.root.bind("<KeyRelease>", self._on_key_release)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        # Bắt đầu game
        self._start_game()

    def _create_cars(self):
        """Tạo xe người chơi và 3 xe AI."""
        self.player_car = RaceCar(
            name="BẠN", color=COLORS["player_car"],
            angle=0.0, is_player=True,
            speed_mult=1.0, lane_offset=30,
        )
        self.ai_cars = [
            RaceCar("AI-Alpha", COLORS["ai1_car"], angle=math.pi * 0.5,
                    speed_mult=0.85, lane_offset=-30),
            RaceCar("AI-Beta", COLORS["ai2_car"], angle=math.pi,
                    speed_mult=0.92, lane_offset=0),
            RaceCar("AI-Gamma", COLORS["ai3_car"], angle=math.pi * 1.5,
                    speed_mult=0.78, lane_offset=-60),
        ]
        self.all_cars = [self.player_car] + self.ai_cars

    # =========================================================================
    #   XÂY DỰNG GIAO DIỆN (UI BUILDING)
    # =========================================================================

    def _build_ui(self):
        """Xây dựng toàn bộ giao diện."""
        # Cấu hình style
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("Header.TFrame", background="#161b22")
        style.configure("Header.TLabel", background="#161b22",
                        foreground=COLORS["text_primary"], font=("Segoe UI", 11))
        style.configure("Title.TLabel", background="#161b22",
                        foreground="#58a6ff", font=("Segoe UI", 14, "bold"))
        style.configure("Status.TFrame", background="#0d1117")
        style.configure("Status.TLabel", background="#0d1117",
                        foreground=COLORS["text_dim"], font=("Segoe UI", 10))
        style.configure("Green.TButton", font=("Segoe UI", 10, "bold"))
        style.configure("Red.TButton", font=("Segoe UI", 10, "bold"))

        # === HEADER BAR ===
        header = ttk.Frame(self.root, style="Header.TFrame", padding=(15, 8))
        header.pack(fill=tk.X)

        ttk.Label(header, text="🏎️ RACING LATENCY LAB",
                  style="Title.TLabel").pack(side=tk.LEFT)

        # Control panel (bên phải header)
        ctrl_frame = ttk.Frame(header, style="Header.TFrame")
        ctrl_frame.pack(side=tk.RIGHT)

        ttk.Label(ctrl_frame, text="Server:", style="Header.TLabel").pack(
            side=tk.LEFT, padx=(0, 5))

        self.server_var = tk.StringVar(value="Localhost (5ms)")
        server_combo = ttk.Combobox(
            ctrl_frame, textvariable=self.server_var,
            values=list(DELAY_PROFILES.keys()),
            state="readonly", width=18, font=("Segoe UI", 10),
        )
        server_combo.pack(side=tk.LEFT, padx=(0, 10))
        server_combo.bind("<<ComboboxSelected>>", self._on_server_change)

        self.btn_start = ttk.Button(ctrl_frame, text="⏸ Dừng",
                                    command=self._toggle_pause,
                                    style="Green.TButton")
        self.btn_start.pack(side=tk.LEFT, padx=(0, 5))

        self.btn_reset = ttk.Button(ctrl_frame, text="🔄 Reset",
                                    command=self._reset_game,
                                    style="Red.TButton")
        self.btn_reset.pack(side=tk.LEFT)

        # === CANVAS GAME ===
        canvas_frame = tk.Frame(self.root, bg="#000000", padx=2, pady=2)
        canvas_frame.pack(padx=10, pady=(5, 5))

        self.canvas = tk.Canvas(
            canvas_frame,
            width=CANVAS_WIDTH, height=CANVAS_HEIGHT,
            bg=COLORS["grass"],
            highlightthickness=0,
        )
        self.canvas.pack()

        # === STATUS BAR ===
        status = ttk.Frame(self.root, style="Status.TFrame", padding=(15, 6))
        status.pack(fill=tk.X)

        self.status_label = ttk.Label(
            status,
            text="🎮 Dùng phím ↑↓←→ hoặc W/A/S/D để điều khiển  |  "
                 "SPACE: Tăng tốc  |  ESC: Thoát",
            style="Status.TLabel",
        )
        self.status_label.pack(side=tk.LEFT)

        self.fps_label = ttk.Label(status, text="FPS: --", style="Status.TLabel")
        self.fps_label.pack(side=tk.RIGHT)

    # =========================================================================
    #   XỬ LÝ INPUT (INPUT HANDLING)
    # =========================================================================

    def _on_key_press(self, event):
        k = event.keysym.lower()
        if k in ("up", "w"):
            self.keys["up"] = True
        elif k in ("down", "s"):
            self.keys["down"] = True
        elif k in ("left", "a"):
            self.keys["left"] = True
        elif k in ("right", "d"):
            self.keys["right"] = True
        elif k == "space":
            self.keys["up"] = True  # Space = tăng tốc
        elif k == "escape":
            self._on_close()

    def _on_key_release(self, event):
        k = event.keysym.lower()
        if k in ("up", "w"):
            self.keys["up"] = False
        elif k in ("down", "s"):
            self.keys["down"] = False
        elif k in ("left", "a"):
            self.keys["left"] = False
        elif k in ("right", "d"):
            self.keys["right"] = False
        elif k == "space":
            self.keys["up"] = False

    def _on_server_change(self, _event=None):
        """Thay đổi server mô phỏng."""
        name = self.server_var.get()
        self.server.set_delay(name)
        # Cập nhật logger environment
        env_key = name.split("(")[0].strip().lower().replace(" ", "")
        if "singapore" in name.lower():
            env_key = "singapore"
        elif "us" in name.lower():
            env_key = "us"
        else:
            env_key = "localhost"
        self.logger.set_environment(env_key)
        # Reset telemetry
        self.rtt_history.clear()
        self.current_rtt = 0.0
        self.avg_rtt = 0.0
        self.jitter = 0.0
        self.min_rtt = float("inf")
        self.max_rtt = 0.0
        self.packets_sent = 0
        self.packets_received = 0

    def _toggle_pause(self):
        self.paused = not self.paused
        self.btn_start.configure(
            text="▶ Tiếp tục" if self.paused else "⏸ Dừng"
        )

    def _reset_game(self):
        """Reset toàn bộ game."""
        self._create_cars()
        self._on_server_change()
        self.game_time = 0.0
        self.frame_count = 0

    # =========================================================================
    #   VÒNG LẶP GAME (GAME LOOP)
    # =========================================================================

    def _start_game(self):
        self.running = True
        self.last_update = time.time()
        self._game_loop()

    def _game_loop(self):
        """
        Vòng lặp chính ~60 FPS sử dụng root.after().

        Mỗi frame:
            1. Tính delta time
            2. Xử lý input người chơi (gửi lên server giả lập)
            3. Cập nhật xe AI
            4. Mô phỏng RTT (tính toán delay)
            5. Vẽ lại toàn bộ canvas
        """
        if not self.running:
            return

        now = time.time()
        dt = min(now - self.last_update, 0.05)  # Cap delta time
        self.last_update = now

        if not self.paused:
            self.game_time += dt

            # 1. Xử lý input người chơi
            self._process_player_input(dt)

            # 2. Cập nhật AI
            for ai in self.ai_cars:
                ai.update_ai(dt)

            # 3. Mô phỏng RTT
            self._simulate_network()

        # 4. Vẽ
        self._render()

        # 5. Tính FPS
        self.frame_count += 1
        if now - self.last_fps_time >= 0.5:
            self.fps = self.frame_count / (now - self.last_fps_time)
            self.frame_count = 0
            self.last_fps_time = now
            self.fps_label.configure(text=f"FPS: {self.fps:.0f}")

        # Lặp lại sau ~16ms (60 FPS)
        self.root.after(16, self._game_loop)

    def _process_player_input(self, dt: float):
        """Xử lý input người chơi và cập nhật vị trí xe."""
        car = self.player_car
        accel = 0.0

        if self.keys["up"]:
            accel = CAR_SPEED_BASE * 1.3
        elif self.keys["down"]:
            accel = -CAR_SPEED_BASE * 0.5
        else:
            # Tốc độ tự nhiên (xe lăn theo quán tính)
            accel = CAR_SPEED_BASE * 0.6

        # Chuyển lane (trái/phải = dịch sang lane trong/ngoài)
        if self.keys["left"]:
            car.lane_offset = max(-70, car.lane_offset - 80 * dt)
        if self.keys["right"]:
            car.lane_offset = min(70, car.lane_offset + 80 * dt)

        car.speed = accel
        car.angle += car.speed
        car._check_lap()
        car._update_trail()

    def _simulate_network(self):
        """
        Mô phỏng giao tiếp mạng và tính RTT.

        Luồng:
            1. Client gửi input (ghi timestamp)
            2. Server xử lý (thêm delay giả lập)
            3. Client nhận ACK → RTT = now - timestamp + delay
        """
        # Gửi input lên server mỗi vài frame
        if self.frame_count % 2 == 0:
            self.seq += 1
            self.packets_sent += 1
            send_time = time.time()

            input_data = {
                "type": "input",
                "timestamp": send_time,
                "seq": self.seq,
                **self.keys,
            }

            # Server xử lý
            ack = self.server.process_input(input_data)

            # Mô phỏng RTT = delay mạng + jitter ngẫu nhiên nhỏ
            base_delay = ack["delay_applied"]
            # Thêm jitter thực tế (±15% biến thiên)
            jitter_factor = random.gauss(1.0, 0.15)
            simulated_rtt = base_delay * max(0.5, jitter_factor)
            rtt_ms = simulated_rtt * 1000

            self.packets_received += 1
            self.current_rtt = rtt_ms
            self.rtt_history.append(rtt_ms)

            # Tính thống kê
            if self.rtt_history:
                self.avg_rtt = sum(self.rtt_history) / len(self.rtt_history)
            self.min_rtt = min(self.min_rtt, rtt_ms)
            self.max_rtt = max(self.max_rtt, rtt_ms)

            if len(self.rtt_history) > 1:
                vals = list(self.rtt_history)
                diffs = [abs(vals[i] - vals[i - 1]) for i in range(1, len(vals))]
                self.jitter = sum(diffs) / len(diffs)

            # Ghi log
            server_ms = ack["server_process_time"] * 1000
            self.logger.log(rtt_ms, server_ms, self.seq)

    # =========================================================================
    #   VẼ ĐỒ HỌA (RENDERING)
    # =========================================================================

    def _render(self):
        """Vẽ lại toàn bộ canvas mỗi frame."""
        self.canvas.delete("all")

        self._draw_grass()
        self._draw_track()
        self._draw_finish_line()
        self._draw_trails()
        self._draw_cars()
        self._draw_position_markers()
        self._draw_hud()
        self._draw_minimap()
        self._draw_leaderboard()

    def _draw_grass(self):
        """Vẽ nền cỏ với pattern sọc."""
        self.canvas.create_rectangle(
            0, 0, CANVAS_WIDTH, CANVAS_HEIGHT,
            fill=COLORS["grass"], outline="",
        )
        # Sọc cỏ nhạt (cosmetic)
        for y in range(0, CANVAS_HEIGHT, 30):
            if (y // 30) % 2 == 0:
                self.canvas.create_rectangle(
                    0, y, CANVAS_WIDTH, y + 15,
                    fill=COLORS["grass_light"], outline="",
                )

    def _draw_track(self):
        """
        Vẽ đường đua oval với viền, lề, vạch kẻ.

        Cấu trúc từ ngoài vào:
            1. Viền curb (đỏ-trắng xen kẽ)
            2. Mặt đường asphalt
            3. Vạch kẻ đường nét đứt (giữa track)
            4. Viền curb trong
            5. Đảo cỏ giữa
        """
        cx, cy = TRACK_CENTER_X, TRACK_CENTER_Y

        # Viền curb ngoài (đỏ-trắng)
        self._draw_curb_oval(cx, cy, TRACK_RX_OUTER + 12, TRACK_RY_OUTER + 12, 12)

        # Mặt đường ngoài
        self.canvas.create_oval(
            cx - TRACK_RX_OUTER, cy - TRACK_RY_OUTER,
            cx + TRACK_RX_OUTER, cy + TRACK_RY_OUTER,
            fill=COLORS["track"], outline=COLORS["track_edge"], width=2,
        )

        # Vạch kẻ đường giữa track (nét đứt)
        self._draw_dashed_oval(cx, cy, TRACK_RX_MID, TRACK_RY_MID,
                               COLORS["line_white"], dash_len=25, gap_len=20)

        # Viền curb trong
        self._draw_curb_oval(cx, cy, TRACK_RX_INNER + 8, TRACK_RY_INNER + 8, 8)

        # Đảo cỏ giữa
        self.canvas.create_oval(
            cx - TRACK_RX_INNER, cy - TRACK_RY_INNER,
            cx + TRACK_RX_INNER, cy + TRACK_RY_INNER,
            fill=COLORS["grass"], outline=COLORS["track_edge"], width=2,
        )

        # Sọc cỏ giữa đảo
        for i in range(-5, 6):
            ry = TRACK_RY_INNER - 20
            if ry <= 0:
                break
            y_off = i * 25
            if abs(y_off) < ry:
                half_w = TRACK_RX_INNER * math.sqrt(1 - (y_off / ry) ** 2) * 0.7
                self.canvas.create_line(
                    cx - half_w, cy + y_off, cx + half_w, cy + y_off,
                    fill=COLORS["grass_light"], width=2,
                )

    def _draw_curb_oval(self, cx: float, cy: float,
                        rx: float, ry: float, width: float):
        """Vẽ viền đường curb đỏ-trắng xen kẽ."""
        segments = 40
        for i in range(segments):
            a1 = 2 * math.pi * i / segments
            a2 = 2 * math.pi * (i + 1) / segments
            color = COLORS["curb_red"] if i % 2 == 0 else COLORS["curb_white"]

            points = []
            # Cung ngoài
            steps = 4
            for s in range(steps + 1):
                a = a1 + (a2 - a1) * s / steps
                points.append(cx + rx * math.cos(a))
                points.append(cy + ry * math.sin(a))
            # Cung trong (ngược chiều)
            for s in range(steps, -1, -1):
                a = a1 + (a2 - a1) * s / steps
                points.append(cx + (rx - width) * math.cos(a))
                points.append(cy + (ry - width) * math.sin(a))

            if len(points) >= 6:
                self.canvas.create_polygon(points, fill=color, outline="")

    def _draw_dashed_oval(self, cx: float, cy: float,
                          rx: float, ry: float, color: str,
                          dash_len: int = 20, gap_len: int = 15):
        """Vẽ oval nét đứt."""
        total_segments = 80
        drawing = True
        accum = 0

        for i in range(total_segments):
            a1 = 2 * math.pi * i / total_segments
            a2 = 2 * math.pi * (i + 1) / total_segments
            x1 = cx + rx * math.cos(a1)
            y1 = cy + ry * math.sin(a1)
            x2 = cx + rx * math.cos(a2)
            y2 = cy + ry * math.sin(a2)

            seg_len = math.hypot(x2 - x1, y2 - y1)
            accum += seg_len

            if drawing:
                self.canvas.create_line(x1, y1, x2, y2, fill=color, width=2)
                if accum > dash_len:
                    drawing = False
                    accum = 0
            else:
                if accum > gap_len:
                    drawing = True
                    accum = 0

    def _draw_finish_line(self):
        """Vẽ vạch đích (checkered flag pattern) ở góc 0 (bên phải)."""
        cx, cy = TRACK_CENTER_X, TRACK_CENTER_Y
        # Vạch đích ở góc 0° (bên phải track)
        x_start = cx + TRACK_RX_INNER + 2
        x_end = cx + TRACK_RX_OUTER - 2
        y_center = cy

        block = 10
        rows = 8
        cols = int((x_end - x_start) / block)

        for r in range(rows):
            for c in range(cols):
                color = "#FFFFFF" if (r + c) % 2 == 0 else "#000000"
                bx = x_start + c * block
                by = y_center - (rows * block) // 2 + r * block
                self.canvas.create_rectangle(
                    bx, by, bx + block, by + block,
                    fill=color, outline="",
                )

    def _draw_trails(self):
        """Vẽ vệt khói/lốp phía sau xe."""
        for car in self.all_cars:
            trail = list(car.trail)
            now = time.time()
            for i, (tx, ty, t) in enumerate(trail):
                age = now - t
                if age > 1.0:
                    continue
                alpha_factor = 1.0 - age
                size = 2 + alpha_factor * 4
                # Màu nhạt dần
                gray = int(100 + 80 * alpha_factor)
                grey_hex = f"#{gray:02x}{gray:02x}{gray:02x}"
                self.canvas.create_oval(
                    tx - size, ty - size, tx + size, ty + size,
                    fill=grey_hex, outline="",
                )

    def _draw_cars(self):
        """Vẽ tất cả xe đua với hình dạng chi tiết."""
        # Sắp xếp theo vị trí Y (xe ở trên vẽ trước → pseudo depth)
        sorted_cars = sorted(self.all_cars,
                             key=lambda c: c.get_track_position()[1])

        for car in sorted_cars:
            self._draw_single_car(car)

    def _draw_single_car(self, car: RaceCar):
        """
        Vẽ 1 xe đua chi tiết.

        Cấu trúc xe:
            - Bóng (shadow)
            - Thân xe chính (body)
            - Kính chắn gió (windshield)
            - 4 bánh xe
            - Điểm sáng (highlight)
            - Tên người chơi phía trên
        """
        x, y = car.get_track_position()
        heading = car.get_heading()
        cos_h = math.cos(heading)
        sin_h = math.sin(heading)

        half_l = CAR_LENGTH / 2
        half_w = CAR_WIDTH_HALF

        # Hàm xoay điểm quanh tâm xe
        def rot(px, py):
            return (x + px * cos_h - py * sin_h,
                    y + px * sin_h + py * cos_h)

        # === BÓNG ===
        shadow_pts = [
            rot(-half_l + 3, -half_w + 3),
            rot(half_l + 3, -half_w + 1 + 3),
            rot(half_l + 3, half_w - 1 + 3),
            rot(-half_l + 3, half_w + 3),
        ]
        self.canvas.create_polygon(
            *[c for p in shadow_pts for c in p],
            fill="#222222", outline="",
        )

        # === 4 BÁNH XE ===
        wheel_positions = [
            (-half_l + 5, -half_w - 2),    # Sau trái
            (-half_l + 5, half_w + 2),      # Sau phải
            (half_l - 8, -half_w - 2),      # Trước trái
            (half_l - 8, half_w + 2),       # Trước phải
        ]
        for wp_x, wp_y in wheel_positions:
            wx, wy = rot(wp_x, wp_y)
            # Bánh xe hình chữ nhật nhỏ
            wpts = []
            for dx, dy in [(-4, -2), (4, -2), (4, 2), (-4, 2)]:
                wpts.append(wx + dx * cos_h - dy * sin_h)
                wpts.append(wy + dx * sin_h + dy * cos_h)
            self.canvas.create_polygon(*wpts, fill="#222222", outline="#111111")

        # === THÂN XE ===
        body = [
            rot(-half_l, -half_w),
            rot(half_l - 3, -half_w + 1),
            rot(half_l, 0),                 # Mũi xe nhọn
            rot(half_l - 3, half_w - 1),
            rot(-half_l, half_w),
        ]
        self.canvas.create_polygon(
            *[c for p in body for c in p],
            fill=car.color, outline="#000000", width=1,
        )

        # === KÍNH CHẮN GIÓ ===
        ws_pts = [
            rot(half_l * 0.15, -half_w + 3),
            rot(half_l * 0.55, -half_w + 3),
            rot(half_l * 0.55, half_w - 3),
            rot(half_l * 0.15, half_w - 3),
        ]
        # Màu kính nhạt hơn
        r_val = min(255, int(car.color[1:3], 16) + 80) if car.color.startswith("#") else 200
        g_val = min(255, int(car.color[3:5], 16) + 80) if car.color.startswith("#") else 220
        b_val = min(255, int(car.color[5:7], 16) + 80) if car.color.startswith("#") else 255
        ws_color = f"#{r_val:02x}{g_val:02x}{b_val:02x}"
        self.canvas.create_polygon(
            *[c for p in ws_pts for c in p],
            fill=ws_color, outline="",
        )

        # === HIGHLIGHT (SỌC TRANG TRÍ) ===
        stripe = [
            rot(-half_l + 6, -2),
            rot(half_l - 12, -2),
            rot(half_l - 12, 2),
            rot(-half_l + 6, 2),
        ]
        self.canvas.create_polygon(
            *[c for p in stripe for c in p],
            fill="#cccccc", outline="",
        )

        # === TÊN NGƯỜI CHƠI ===
        name_x, name_y = x, y - half_w - 16
        # Nền tên
        tw = len(car.name) * 7 + 10
        self.canvas.create_rectangle(
            name_x - tw // 2, name_y - 8,
            name_x + tw // 2, name_y + 8,
            fill="#1a1a1a", outline="",
        )
        self.canvas.create_text(
            name_x, name_y,
            text=car.name, fill="white",
            font=("Segoe UI", 9, "bold"),
        )

    def _draw_position_markers(self):
        """Vẽ đánh dấu checkpoint trên track."""
        cx, cy = TRACK_CENTER_X, TRACK_CENTER_Y
        markers = [
            (0, "START"), (math.pi / 2, "C1"),
            (math.pi, "C2"), (3 * math.pi / 2, "C3"),
        ]
        for angle, label in markers:
            mx = cx + (TRACK_RX_OUTER + 25) * math.cos(angle)
            my = cy + (TRACK_RY_OUTER + 25) * math.sin(angle)
            self.canvas.create_text(
                mx, my, text=label,
                fill=COLORS["text_dim"],
                font=("Segoe UI", 8),
            )

    def _draw_hud(self):
        """
        Vẽ HUD (Heads-Up Display) telemetry.

        Hiển thị:
            - Ping / RTT hiện tại
            - Ping trung bình
            - Jitter
            - Min / Max latency
            - Vòng đua hiện tại
            - Tốc độ xe
            - Biểu đồ ping mini
        """
        hud_x, hud_y = 15, 15
        hud_w, hud_h = 260, 340

        # Nền HUD
        self.canvas.create_rectangle(
            hud_x, hud_y, hud_x + hud_w, hud_y + hud_h,
            fill=COLORS["hud_bg"], outline=COLORS["hud_border"], width=2,
        )

        # Header HUD
        self.canvas.create_rectangle(
            hud_x, hud_y, hud_x + hud_w, hud_y + 32,
            fill="#21262d", outline="",
        )
        self.canvas.create_text(
            hud_x + hud_w // 2, hud_y + 16,
            text="📡 NETWORK TELEMETRY",
            fill="#58a6ff", font=("Segoe UI", 11, "bold"),
        )

        # Nội dung HUD
        left = hud_x + 15
        right = hud_x + hud_w - 15
        y = hud_y + 48

        # Ping
        ping_color = COLORS["ping_good"]
        if self.current_rtt > 150:
            ping_color = COLORS["ping_bad"]
        elif self.current_rtt > 50:
            ping_color = COLORS["ping_mid"]

        self.canvas.create_text(left, y, text="PING:", anchor="w",
                                fill=COLORS["text_dim"], font=("Consolas", 11))
        self.canvas.create_text(right, y, text=f"{self.current_rtt:.1f} ms",
                                anchor="e", fill=ping_color,
                                font=("Consolas", 14, "bold"))
        y += 26

        # AVG
        self.canvas.create_text(left, y, text="AVG:", anchor="w",
                                fill=COLORS["text_dim"], font=("Consolas", 10))
        self.canvas.create_text(right, y, text=f"{self.avg_rtt:.1f} ms",
                                anchor="e", fill=COLORS["text_primary"],
                                font=("Consolas", 11))
        y += 22

        # Jitter
        self.canvas.create_text(left, y, text="JITTER:", anchor="w",
                                fill=COLORS["text_dim"], font=("Consolas", 10))
        self.canvas.create_text(right, y, text=f"{self.jitter:.1f} ms",
                                anchor="e", fill=COLORS["text_primary"],
                                font=("Consolas", 11))
        y += 22

        # Min / Max
        min_val = self.min_rtt if self.min_rtt != float("inf") else 0
        self.canvas.create_text(left, y, text="MIN:", anchor="w",
                                fill=COLORS["text_dim"], font=("Consolas", 10))
        self.canvas.create_text(left + 80, y, text=f"{min_val:.1f}",
                                anchor="w", fill=COLORS["ping_good"],
                                font=("Consolas", 10))
        self.canvas.create_text(left + 130, y, text="MAX:", anchor="w",
                                fill=COLORS["text_dim"], font=("Consolas", 10))
        self.canvas.create_text(right, y, text=f"{self.max_rtt:.1f}",
                                anchor="e", fill=COLORS["ping_bad"],
                                font=("Consolas", 10))
        y += 22

        # Server
        self.canvas.create_text(left, y, text="SERVER:", anchor="w",
                                fill=COLORS["text_dim"], font=("Consolas", 10))
        self.canvas.create_text(right, y, text=self.server_var.get().split("(")[0].strip(),
                                anchor="e", fill="#58a6ff",
                                font=("Consolas", 10, "bold"))
        y += 22

        # Packets
        self.canvas.create_text(left, y, text="PACKETS:", anchor="w",
                                fill=COLORS["text_dim"], font=("Consolas", 10))
        self.canvas.create_text(right, y, text=f"{self.packets_sent}/{self.packets_received}",
                                anchor="e", fill=COLORS["text_primary"],
                                font=("Consolas", 10))
        y += 28

        # === MINI GRAPH: Biểu đồ ping nhỏ ===
        self.canvas.create_text(left, y, text="RTT Graph:", anchor="w",
                                fill=COLORS["text_dim"], font=("Consolas", 9))
        y += 14

        graph_x = hud_x + 15
        graph_y = y
        graph_w = hud_w - 30
        graph_h = 55

        # Nền biểu đồ
        self.canvas.create_rectangle(
            graph_x, graph_y, graph_x + graph_w, graph_y + graph_h,
            fill="#161b22", outline="#30363d",
        )

        # Vẽ dữ liệu
        if len(self.rtt_history) > 1:
            max_val = max(self.rtt_history) * 1.2 if max(self.rtt_history) > 0 else 10
            points = []
            data = list(self.rtt_history)
            for i, val in enumerate(data):
                px = graph_x + (i / (len(data) - 1)) * graph_w
                py = graph_y + graph_h - (val / max_val) * graph_h
                py = max(graph_y + 2, min(graph_y + graph_h - 2, py))
                points.extend([px, py])

            if len(points) >= 4:
                self.canvas.create_line(
                    *points, fill=ping_color, width=1.5, smooth=True,
                )

        # Vòng đua + Tốc độ
        y = graph_y + graph_h + 10
        self.canvas.create_text(left, y, text=f"🏁 Vòng: {self.player_car.lap}",
                                anchor="w", fill=COLORS["text_primary"],
                                font=("Segoe UI", 10, "bold"))
        speed_kmh = abs(self.player_car.speed) * 6000
        self.canvas.create_text(right, y, text=f"⚡ {speed_kmh:.0f} km/h",
                                anchor="e", fill=COLORS["line_yellow"],
                                font=("Segoe UI", 10, "bold"))

    def _draw_minimap(self):
        """Vẽ minimap ở góc phải dưới."""
        mm_x = CANVAS_WIDTH - 160
        mm_y = CANVAS_HEIGHT - 140
        mm_w, mm_h = 140, 120

        # Nền
        self.canvas.create_rectangle(
            mm_x, mm_y, mm_x + mm_w, mm_y + mm_h,
            fill="#0d1117", outline=COLORS["hud_border"], width=1,
        )

        # Header
        self.canvas.create_text(
            mm_x + mm_w // 2, mm_y + 10,
            text="MINIMAP", fill=COLORS["text_dim"],
            font=("Segoe UI", 8),
        )

        # Track outline (thu nhỏ)
        mcx = mm_x + mm_w // 2
        mcy = mm_y + mm_h // 2 + 5
        mrx = 55
        mry = 35

        self.canvas.create_oval(
            mcx - mrx, mcy - mry, mcx + mrx, mcy + mry,
            outline=COLORS["track_edge"], width=1, fill="",
        )

        # Vị trí các xe
        for car in self.all_cars:
            angle = car.angle
            rx_ratio = TRACK_RX_MID + car.lane_offset
            ry_ratio = TRACK_RY_MID + car.lane_offset
            # Scale xuống minimap
            px = mcx + (rx_ratio / TRACK_RX_OUTER) * mrx * math.cos(angle)
            py = mcy + (ry_ratio / TRACK_RY_OUTER) * mry * math.sin(angle)

            size = 5 if car.is_player else 3
            self.canvas.create_oval(
                px - size, py - size, px + size, py + size,
                fill=car.color, outline="white" if car.is_player else "",
            )

    def _draw_leaderboard(self):
        """Vẽ bảng xếp hạng ở góc phải trên."""
        lb_x = CANVAS_WIDTH - 200
        lb_y = 15
        lb_w = 180
        lb_h = 140

        # Nền
        self.canvas.create_rectangle(
            lb_x, lb_y, lb_x + lb_w, lb_y + lb_h,
            fill=COLORS["hud_bg"], outline=COLORS["hud_border"], width=2,
        )

        # Header
        self.canvas.create_rectangle(
            lb_x, lb_y, lb_x + lb_w, lb_y + 28,
            fill="#21262d", outline="",
        )
        self.canvas.create_text(
            lb_x + lb_w // 2, lb_y + 14,
            text="🏆 XẾP HẠNG", fill="#e3b341",
            font=("Segoe UI", 10, "bold"),
        )

        # Sắp xếp theo vòng + tiến trình
        sorted_cars = sorted(
            self.all_cars,
            key=lambda c: (c.lap, c.angle % (2 * math.pi)),
            reverse=True,
        )

        y_pos = lb_y + 38
        medals = ["🥇", "🥈", "🥉", "  4."]
        for i, car in enumerate(sorted_cars):
            medal = medals[i] if i < len(medals) else f"  {i + 1}."
            text = f"{medal} {car.name}"

            color = COLORS["text_primary"] if car.is_player else COLORS["text_dim"]
            font_w = "bold" if car.is_player else "normal"

            self.canvas.create_text(
                lb_x + 12, y_pos, text=text, anchor="w",
                fill=color, font=("Segoe UI", 10, font_w),
            )

            # Vòng
            self.canvas.create_text(
                lb_x + lb_w - 12, y_pos,
                text=f"L{car.lap}", anchor="e",
                fill=car.color, font=("Consolas", 9),
            )

            y_pos += 24

    # =========================================================================
    #   ĐÓNG ỨNG DỤNG
    # =========================================================================

    def _on_close(self):
        """Dọn dẹp và đóng ứng dụng."""
        self.running = False
        self.logger.close()
        self.root.destroy()


# ============================================================================
#   ENTRY POINT
# ============================================================================

def main():
    root = tk.Tk()

    # Căn giữa cửa sổ
    sw = root.winfo_screenwidth()
    sh = root.winfo_screenheight()
    win_w = CANVAS_WIDTH + 24
    win_h = CANVAS_HEIGHT + 120
    x_pos = (sw - win_w) // 2
    y_pos = max(0, (sh - win_h) // 2 - 30)
    root.geometry(f"{win_w}x{win_h}+{x_pos}+{y_pos}")

    app = RacingGameApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
