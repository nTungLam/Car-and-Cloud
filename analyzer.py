"""
=============================================================================
  ANALYZER.PY - Bảng Phân Tích Độ Trễ Mạng (Latency Analysis Dashboard)
=============================================================================
  Mô tả:
    Đọc dữ liệu từ latency_log.csv, phân tích thống kê,
    và tạo các biểu đồ trực quan so sánh hiệu năng mạng
    giữa các môi trường server khác nhau.

  Tính năng:
    1. Đọc & làm sạch dữ liệu CSV bằng Pandas
    2. Tính chỉ số thống kê: Mean, Median, Std, Min, Max, Jitter
    3. Tạo 6 biểu đồ matplotlib:
       - RTT theo thời gian (time series)
       - So sánh phân phối RTT (box plot)
       - Histogram RTT theo môi trường
       - CDF (hàm phân phối tích lũy)
       - Jitter theo thời gian
       - Bảng tóm tắt thống kê

  Cách chạy:
    python analyzer.py [--file <đường_dẫn_csv>]
    Ví dụ: python analyzer.py --file latency_log.csv
=============================================================================
"""

import pandas as pd
import matplotlib.pyplot as plt
import matplotlib
import numpy as np
import argparse
import os
import sys

# Cấu hình matplotlib cho font Unicode (hỗ trợ tiếng Việt)
matplotlib.rcParams["font.family"] = "DejaVu Sans"
matplotlib.rcParams["figure.figsize"] = (16, 10)
matplotlib.rcParams["figure.dpi"] = 100

# Bảng màu cho từng môi trường
ENV_COLORS = {
    "localhost": "#4CAF50",   # Xanh lá
    "singapore": "#2196F3",   # Xanh dương
    "us": "#F44336",          # Đỏ
}

ENV_LABELS = {
    "localhost": "Localhost (5ms)",
    "singapore": "Singapore (40ms)",
    "us": "US West (250ms)",
}


# ============================================================================
#   ĐỌC & XỬ LÝ DỮ LIỆU (DATA LOADING & PREPROCESSING)
# ============================================================================

def load_data(filepath: str) -> pd.DataFrame:
    """
    Đọc file CSV latency log và tiền xử lý.

    Các bước xử lý:
        1. Đọc CSV với pandas
        2. Chuyển đổi kiểu dữ liệu (timestamp → datetime)
        3. Loại bỏ giá trị bất thường (outliers) nếu cần
        4. Sắp xếp theo thời gian

    Trả về: DataFrame đã được làm sạch
    """
    if not os.path.exists(filepath):
        print(f"[LOI] Khong tim thay file: {filepath}")
        print("Hay chay game (client.py + server.py) truoc de tao du lieu!")
        sys.exit(1)

    df = pd.read_csv(filepath)

    # Kiểm tra dữ liệu rỗng
    if df.empty:
        print("[LOI] File CSV rong, khong co du lieu de phan tich.")
        sys.exit(1)

    # Chuyển timestamp sang datetime
    df["datetime"] = pd.to_datetime(df["timestamp"], unit="s")

    # Tạo cột thời gian tương đối (giây từ điểm bắt đầu)
    df["elapsed_sec"] = df["timestamp"] - df["timestamp"].min()

    # Loại bỏ giá trị RTT âm hoặc bất thường (> 5000ms)
    df = df[(df["rtt_ms"] >= 0) & (df["rtt_ms"] < 5000)]

    # Sắp xếp theo thời gian
    df = df.sort_values("timestamp").reset_index(drop=True)

    print(f"[DU LIEU] Da doc {len(df)} ban ghi tu {filepath}")
    print(f"[DU LIEU] Cac moi truong: {df['environment'].unique().tolist()}")

    return df


# ============================================================================
#   TÍNH TOÁN THỐNG KÊ (STATISTICAL ANALYSIS)
# ============================================================================

def calculate_statistics(df: pd.DataFrame) -> pd.DataFrame:
    """
    Tính các chỉ số thống kê cho từng môi trường.

    Các chỉ số:
        - count:   Tổng số mẫu
        - mean:    Trung bình RTT (ms)
        - median:  Trung vị RTT (ms)
        - std:     Độ lệch chuẩn (Standard Deviation)
        - min:     RTT nhỏ nhất
        - max:     RTT lớn nhất
        - p95:     Percentile 95 (95% gói tin có RTT thấp hơn giá trị này)
        - p99:     Percentile 99
        - jitter:  Trung bình |RTT[i] - RTT[i-1]| (biến thiên giữa 2 gói liên tiếp)

    Jitter (Biến thiên độ trễ):
        ─────────────────────────────────────────────────
        Jitter đo mức độ DAO ĐỘNG của độ trễ.
        Jitter thấp → mạng ổn định → game mượt
        Jitter cao  → mạng không ổn định → game giật

        Công thức: Jitter = mean(|RTT[i] - RTT[i-1]|)
        Đây là cách tính jitter phổ biến trong RFC 3550 (RTP protocol).
        ─────────────────────────────────────────────────
    """
    stats_list = []

    for env in df["environment"].unique():
        env_data = df[df["environment"] == env]["rtt_ms"]

        # Tính jitter (biến thiên giữa các gói liên tiếp)
        jitter = env_data.diff().abs().mean() if len(env_data) > 1 else 0

        stats_list.append({
            "Moi Truong": ENV_LABELS.get(env, env),
            "So Mau": len(env_data),
            "TB (ms)": round(env_data.mean(), 2),
            "Trung Vi (ms)": round(env_data.median(), 2),
            "Do Lech Chuan": round(env_data.std(), 2),
            "Min (ms)": round(env_data.min(), 2),
            "Max (ms)": round(env_data.max(), 2),
            "P95 (ms)": round(env_data.quantile(0.95), 2),
            "P99 (ms)": round(env_data.quantile(0.99), 2),
            "Jitter (ms)": round(jitter, 2),
        })

    return pd.DataFrame(stats_list)


# ============================================================================
#   TẠO BIỂU ĐỒ (CHART GENERATION)
# ============================================================================

def plot_rtt_timeseries(ax: plt.Axes, df: pd.DataFrame):
    """
    Biểu đồ 1: RTT theo thời gian (Time Series).

    Mỗi môi trường = 1 đường line khác màu.
    Cho thấy xu hướng và biến động RTT theo thời gian thực.
    """
    ax.set_title("RTT Theo Thoi Gian (Time Series)", fontsize=14, fontweight="bold")

    for env in df["environment"].unique():
        env_data = df[df["environment"] == env]
        color = ENV_COLORS.get(env, "#999999")
        label = ENV_LABELS.get(env, env)

        ax.plot(
            env_data["elapsed_sec"],
            env_data["rtt_ms"],
            color=color,
            alpha=0.6,
            linewidth=0.8,
            label=label,
        )

        # Đường trung bình trượt (Moving Average 20 mẫu)
        # ─────────────────────────────────────────────────
        # Moving average giúp nhìn rõ xu hướng (trend) bằng cách
        # làm mượt nhiễu (noise) trong dữ liệu thô.
        # Window = 20 → trung bình 20 mẫu liên tiếp.
        if len(env_data) > 20:
            ma = env_data["rtt_ms"].rolling(window=20).mean()
            ax.plot(
                env_data["elapsed_sec"],
                ma,
                color=color,
                linewidth=2.5,
                linestyle="--",
                label=f"{label} (MA-20)",
            )

    ax.set_xlabel("Thoi Gian (giay)")
    ax.set_ylabel("RTT (ms)")
    ax.legend(loc="upper right", fontsize=9)
    ax.grid(True, alpha=0.3)


def plot_boxplot(ax: plt.Axes, df: pd.DataFrame):
    """
    Biểu đồ 2: Box Plot so sánh phân phối RTT.

    Box plot hiển thị:
        - Hộp (box): Q1 đến Q3 (50% dữ liệu ở giữa)
        - Đường ngang trong hộp: Trung vị (Median)
        - Râu (whiskers): 1.5 * IQR
        - Điểm ngoài (outliers): Giá trị bất thường

    Rất hữu ích để so sánh nhanh các môi trường.
    """
    ax.set_title("Phan Phoi RTT Theo Moi Truong (Box Plot)", fontsize=14, fontweight="bold")

    envs = df["environment"].unique()
    data_groups = [df[df["environment"] == env]["rtt_ms"].values for env in envs]
    labels = [ENV_LABELS.get(env, env) for env in envs]
    colors = [ENV_COLORS.get(env, "#999999") for env in envs]

    bp = ax.boxplot(
        data_groups,
        labels=labels,
        patch_artist=True,
        showmeans=True,
        meanline=True,
    )

    # Tô màu cho từng box
    for patch, color in zip(bp["boxes"], colors):
        patch.set_facecolor(color)
        patch.set_alpha(0.6)

    ax.set_ylabel("RTT (ms)")
    ax.grid(True, alpha=0.3, axis="y")


def plot_histogram(ax: plt.Axes, df: pd.DataFrame):
    """
    Biểu đồ 3: Histogram phân phối RTT.

    Histogram cho thấy TẦN SUẤT xuất hiện của các giá trị RTT.
    Phân phối hẹp & tập trung = mạng ổn định.
    Phân phối rộng & trải đều = mạng không ổn định.
    """
    ax.set_title("Phan Bo Tan Suat RTT (Histogram)", fontsize=14, fontweight="bold")

    for env in df["environment"].unique():
        env_data = df[df["environment"] == env]["rtt_ms"]
        color = ENV_COLORS.get(env, "#999999")
        label = ENV_LABELS.get(env, env)

        ax.hist(
            env_data,
            bins=50,
            color=color,
            alpha=0.5,
            label=label,
            edgecolor="black",
            linewidth=0.5,
        )

    ax.set_xlabel("RTT (ms)")
    ax.set_ylabel("Tan Suat (so lan)")
    ax.legend(fontsize=9)
    ax.grid(True, alpha=0.3, axis="y")


def plot_cdf(ax: plt.Axes, df: pd.DataFrame):
    """
    Biểu đồ 4: CDF - Hàm Phân Phối Tích Lũy
    (Cumulative Distribution Function)

    CDF(x) = % gói tin có RTT ≤ x

    Ví dụ: CDF(50) = 0.95 nghĩa là 95% gói tin có RTT ≤ 50ms.

    Cách đọc biểu đồ:
        - Đường lên nhanh = phần lớn gói tin RTT thấp (tốt)
        - Đường lên chậm = RTT phân tán nhiều (xấu)
        - Đường thẳng đứng ở vạch 90% cho thấy P90 latency
    """
    ax.set_title("Ham Phan Phoi Tich Luy - CDF", fontsize=14, fontweight="bold")

    for env in df["environment"].unique():
        env_data = df[df["environment"] == env]["rtt_ms"].sort_values()
        color = ENV_COLORS.get(env, "#999999")
        label = ENV_LABELS.get(env, env)

        # Tính CDF: y[i] = i / N (từ 0 đến 1)
        cdf = np.arange(1, len(env_data) + 1) / len(env_data)

        ax.plot(
            env_data.values,
            cdf,
            color=color,
            linewidth=2,
            label=label,
        )

    # Vạch tham chiếu 90% và 99%
    ax.axhline(y=0.90, color="gray", linestyle=":", alpha=0.7, label="90th percentile")
    ax.axhline(y=0.99, color="gray", linestyle="--", alpha=0.5, label="99th percentile")

    ax.set_xlabel("RTT (ms)")
    ax.set_ylabel("Ty Le Tich Luy (CDF)")
    ax.legend(fontsize=9)
    ax.grid(True, alpha=0.3)


def plot_jitter(ax: plt.Axes, df: pd.DataFrame):
    """
    Biểu đồ 5: Jitter theo thời gian.

    Jitter = |RTT[i] - RTT[i-1]| (chênh lệch RTT giữa 2 gói liên tiếp)

    Jitter là chỉ số quan trọng trong game thời gian thực:
        - Jitter thấp → chuyển động mượt
        - Jitter cao → giật hình, teleporting
    """
    ax.set_title("Jitter Theo Thoi Gian (|ΔRTT|)", fontsize=14, fontweight="bold")

    for env in df["environment"].unique():
        env_data = df[df["environment"] == env].copy()
        color = ENV_COLORS.get(env, "#999999")
        label = ENV_LABELS.get(env, env)

        # Tính jitter cho từng gói
        jitter = env_data["rtt_ms"].diff().abs()

        ax.plot(
            env_data["elapsed_sec"].iloc[1:],
            jitter.iloc[1:],
            color=color,
            alpha=0.4,
            linewidth=0.5,
        )

        # Moving average jitter
        if len(jitter) > 20:
            ma_jitter = jitter.rolling(window=20).mean()
            ax.plot(
                env_data["elapsed_sec"],
                ma_jitter,
                color=color,
                linewidth=2,
                linestyle="--",
                label=f"{label} (MA-20)",
            )

    ax.set_xlabel("Thoi Gian (giay)")
    ax.set_ylabel("|ΔRTT| (ms)")
    ax.legend(fontsize=9)
    ax.grid(True, alpha=0.3)


def plot_stats_table(ax: plt.Axes, stats_df: pd.DataFrame):
    """
    Biểu đồ 6: Bảng tóm tắt thống kê.

    Hiển thị bảng số liệu dạng formatted table trong matplotlib.
    """
    ax.set_title("Bang Tom Tat Thong Ke", fontsize=14, fontweight="bold")
    ax.axis("off")

    # Tạo bảng
    table_data = []
    columns = stats_df.columns.tolist()

    for _, row in stats_df.iterrows():
        table_data.append([str(v) for v in row.values])

    table = ax.table(
        cellText=table_data,
        colLabels=columns,
        cellLoc="center",
        loc="center",
    )

    # Định dạng bảng
    table.auto_set_font_size(False)
    table.set_fontsize(9)
    table.scale(1, 1.5)

    # Tô màu header
    for j in range(len(columns)):
        cell = table[0, j]
        cell.set_facecolor("#37474F")
        cell.set_text_props(color="white", fontweight="bold")

    # Tô màu xen kẽ các dòng
    for i in range(len(table_data)):
        for j in range(len(columns)):
            cell = table[i + 1, j]
            if i % 2 == 0:
                cell.set_facecolor("#E3F2FD")
            else:
                cell.set_facecolor("#FFFFFF")


# ============================================================================
#   TẠO DASHBOARD TỔNG HỢP (MAIN DASHBOARD)
# ============================================================================

def generate_dashboard(df: pd.DataFrame, output_file: str = "latency_report.png"):
    """
    Tạo dashboard tổng hợp gồm 6 biểu đồ.

    Bố cục (3 hàng x 2 cột):
    ┌──────────────────┬──────────────────┐
    │ 1. Time Series   │ 2. Box Plot      │
    ├──────────────────┼──────────────────┤
    │ 3. Histogram     │ 4. CDF           │
    ├──────────────────┼──────────────────┤
    │ 5. Jitter        │ 6. Stats Table   │
    └──────────────────┴──────────────────┘
    """
    print("\n[PHAN TICH] Dang tao bieu do...")

    # Tính thống kê
    stats_df = calculate_statistics(df)

    # In bảng thống kê ra console
    print("\n" + "=" * 70)
    print("   BANG THONG KE DO TRE MANG (LATENCY STATISTICS)")
    print("=" * 70)
    print(stats_df.to_string(index=False))
    print("=" * 70)

    # Tạo figure với 6 subplot
    fig, axes = plt.subplots(3, 2, figsize=(18, 14))
    fig.suptitle(
        "DASHBOARD PHAN TICH DO TRE MANG - GAME DUA XE 2D",
        fontsize=18,
        fontweight="bold",
        y=0.98,
    )

    # Vẽ 6 biểu đồ
    plot_rtt_timeseries(axes[0, 0], df)
    plot_boxplot(axes[0, 1], df)
    plot_histogram(axes[1, 0], df)
    plot_cdf(axes[1, 1], df)
    plot_jitter(axes[2, 0], df)
    plot_stats_table(axes[2, 1], stats_df)

    # Điều chỉnh layout
    plt.tight_layout(rect=[0, 0, 1, 0.96])

    # Lưu file ảnh
    fig.savefig(output_file, dpi=150, bbox_inches="tight", facecolor="white")
    print(f"\n[XUAT] Da luu bieu do: {output_file}")

    # Hiển thị
    plt.show()
    print("[HOAN THANH] Phan tich hoan tat!")


# ============================================================================
#   ĐIỂM KHỞI CHẠY (ENTRY POINT)
# ============================================================================

def main():
    parser = argparse.ArgumentParser(
        description="Phan Tich Do Tre  Mang - Game Dua Xe 2D"
    )
    parser.add_argument(
        "--file", type=str, default="latency_log.csv",
        help="Duong dan file CSV log do tre (mac dinh: latency_log.csv)"
    )
    parser.add_argument(
        "--output", type=str, default="latency_report.png",
        help="Duong dan file anh ket qua (mac dinh: latency_report.png)"
    )

    args = parser.parse_args()

    # Đọc dữ liệu
    df = load_data(args.file)

    # Tạo dashboard
    generate_dashboard(df, args.output)


if __name__ == "__main__":
    main()
