# 🏎️ GAME ĐUA XE 2D - ĐO LƯỜNG & TỐI ƯU ĐỘ TRỄ MẠNG

> **Đồ án:** Xây dựng kiến trúc Client-Server game đua xe 2D thời gian thực bằng Python.  
> **Mục tiêu:** Đo lường, phân tích và tối ưu hóa độ trễ mạng (Network Latency).  
> **Tác giả:** Nguyễn Tùng Lâm

---

## 📁 Cấu Trúc Project

```
deadlineNguyenTungLam/
│
├── requirements.txt            # Thư viện Python cần cài đặt
├── README.md                   # Hướng dẫn sử dụng (file này)
│
├── server.py                   # Máy chủ TCP - xử lý đa client, mô phỏng độ trễ
├── client.py                   # Client cơ bản - Pygame UI + ghi log RTT
├── client_optimized.py         # Client nâng cao - tích hợp tối ưu hóa
│
├── analyzer.py                 # Phân tích dữ liệu latency + vẽ biểu đồ
├── optimizer.py                # Module kỹ thuật tối ưu mạng
├── game_demo_tkinter.py        # Demo game đua xe giao diện Tkinter
│
└── latency_log.csv             # File log RTT (tự sinh khi chạy game)
```

---

## ⚙️ Cài Đặt

### Yêu cầu hệ thống
- **Python** 3.8 trở lên (khuyến nghị 3.10+)
- **Hệ điều hành:** Windows / macOS / Linux

### Cài thư viện

```bash
pip install -r requirements.txt
```

> **Lưu ý:** `tkinter` đã có sẵn trong Python, không cần cài thêm.

---

## 🚀 Hướng Dẫn Chạy

### 1. Chạy Game Demo Tkinter (Đơn giản nhất)

```bash
python game_demo_tkinter.py
```

> Game đua xe giao diện đẹp, tích hợp sẵn server, chỉ cần 1 lệnh.

---

### 2. Chạy Game Client-Server (Pygame)

Mở **2 Terminal** riêng biệt:

**Terminal 1 – Khởi động Server:**

```bash
# Chế độ Localhost (delay 5ms)
python server.py --delay localhost

# Chế độ Singapore (delay 40ms)
python server.py --delay singapore

# Chế độ US (delay 250ms)
python server.py --delay us
```

**Terminal 2 – Khởi động Client:**

```bash
# Client cơ bản (không tối ưu)
python client.py --env localhost

# Client đã tối ưu (Prediction + Interpolation)
python client_optimized.py --env localhost
```

---

### 3. Thu Thập Dữ Liệu So Sánh

Để có đủ dữ liệu so sánh 3 môi trường, lặp lại quy trình trên:

| Lần | Server Command | Client Command | Thời gian chơi |
|-----|---------------|----------------|-----------------|
| 1   | `python server.py --delay localhost` | `python client.py --env localhost` | 1-2 phút |
| 2   | `python server.py --delay singapore` | `python client.py --env singapore` | 1-2 phút |
| 3   | `python server.py --delay us`        | `python client.py --env us`        | 1-2 phút |

Dữ liệu tự động ghi vào `latency_log.csv`.

---

### 4. Phân Tích Latency

```bash
python analyzer.py
```

> Tạo dashboard 6 biểu  đồ: Time Series, Box Plot, Histogram, CDF, Jitter, Bảng thống kê.  
> Kết quả lưu vào `latency_report.png`.

---

### 5. Test Nén Dữ Liệu

```bash
python optimizer.py --mode test-compress
```

> So sánh kích thước gói tin JSON vs Struct binary.

---

## 🎮 Điều Khiển Trong Game

| Phím | Chức năng |
|------|-----------|
| `↑` `↓` `←` `→` hoặc `W` `A` `S` `D` | Di chuyển xe |
| `P` | Bật/Tắt Client-Side Prediction *(chỉ client_optimized)* |
| `ESC` | Thoát game |

---

## 🔧 Các Kỹ Thuật Tối Ưu Mạng

### 1. Client-Side Prediction
- Xe di chuyển **ngay lập tức** khi nhấn phím, không chờ server.
- Khi nhận server state → **Reconciliation** (hòa giải vị trí).
- **Kết quả:** Perceived latency ≈ 0ms cho xe của mình.

### 2. Entity Interpolation
- Xe người khác di chuyển **mượt mà** (Linear Interpolation giữa 2 snapshot).
- Render ở "quá khứ" 100ms → luôn có đủ dữ liệu nội suy.
- **Kết quả:** Xóa hiện tượng nhảy cóc / teleporting.

### 3. Payload Compression (struct)
- JSON ~120 bytes → Binary struct ~14 bytes (**giảm 88%**).
- Dùng **bitmask** cho input flags, **binary packing** cho float/int.
- **Kết quả:** Tiết kiệm băng thông đáng kể.

### 4. UDP Protocol
- Không bị **Head-of-Line Blocking** như TCP.
- Overhead thấp hơn (không handshake, không ACK tầng transport).
- **Kết quả:** Phù hợp hơn cho dữ liệu thời gian thực.

---

## 📊 Các Chỉ Số Phân Tích

| Chỉ số | Ý nghĩa |
|--------|---------|
| **RTT (Round Trip Time)** | Thời gian gói tin đi và về (ms) |
| **Average Latency** | RTT trung bình |
| **Jitter** | Biến thiên độ trễ (mạng càng ổn định → jitter càng thấp) |
| **P95 / P99** | 95% / 99% gói tin có RTT thấp hơn giá trị này |
| **Packet Loss** | Tỷ lệ mất gói (chỉ đo được với UDP) |

---

## 🛠️ Tech Stack

| Thành phần | Công nghệ |
|-----------|-----------|
| Game UI (demo) | `tkinter` (có sẵn trong Python) |
| Game UI (nâng cao) | `pygame` |
| Networking | Python `socket` (TCP + UDP) / `asyncio` |
| Phân tích dữ liệu | `pandas` |
| Vẽ biểu đồ | `matplotlib` |
| Serialization | `json` + `struct` |

---

## 📝 Ghi Chú

- File `latency_log.csv` được tạo tự động khi chạy game, dữ liệu được **append thêm** (không ghi đè) mỗi lần chơi.
- Server có thể phục vụ **nhiều client cùng lúc** (multi-player).
- Tất cả code tuân thủ **PEP 8** và có **comment tiếng Việt** chi tiết.
