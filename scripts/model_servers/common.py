"""
=============================================================================
 common.py – Phần dùng chung của 3 script setup.py / start.py / stop.py
=============================================================================
 KHÔNG cần sửa tệp này (cấu hình nằm ở config.py cùng thư mục).

 Tệp này làm 3 việc:
   1. Đọc cấu hình của máy đã chọn, kiểm tra giá trị có hợp lệ không.
   2. Tính sẵn các đường dẫn (thư mục tools, models, logs, tệp model...).
   3. Các hàm nhỏ: in tiêu đề, đọc khoá API trong .env, kiểm tra / tắt tiến trình.
=============================================================================
"""

import csv
import io
import subprocess
import sys
from datetime import date
from pathlib import Path

import config as cfg   # config.py nằm cùng thư mục scripts\model_servers\

# Cho phép in tiếng Việt kể cả khi đầu ra bị chuyển hướng vào tệp
# (mặc định Windows dùng bảng mã cũ, gặp chữ "ệ" sẽ báo lỗi).
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")


def fail(msg: str) -> None:
    """In thông báo lỗi rõ ràng rồi DỪNG script (mã thoát 1)."""
    print(f"\n[LỖI] {msg}", file=sys.stderr)
    sys.exit(1)


def step(msg: str) -> None:
    """In tiêu đề một bước cho dễ theo dõi."""
    print(f"\n=== {msg}", flush=True)


# -----------------------------------------------------------------------------
# 1. Đọc + kiểm tra cấu hình
# -----------------------------------------------------------------------------
if sys.platform != "win32":
    fail("Các script này dành cho Windows (tải llama-server.exe bản Windows).")

if cfg.CHON_MAY not in cfg.CAU_HINH_MAY:
    fail(f'CHON_MAY = "{cfg.CHON_MAY}" không có trong CAU_HINH_MAY. '
         f"Chọn một trong: {', '.join(cfg.CAU_HINH_MAY)} (sửa scripts\\model_servers\\config.py).")

MAY = cfg.CHON_MAY
C = dict(cfg.CAU_HINH_MAY[MAY])      # dict thông số của máy đã chọn (bản sao)

# Khoá thêm sau này: config.py cũ không có thì dùng giá trị mặc định (chạy GPU như trước)
for _key, _default in (("EMBED_DEVICE", "gpu"), ("RERANK_DEVICE", "gpu"), ("CPU_THREADS", 0),
                       ("CHAY_SERVER", "ca_hai")):
    C.setdefault(_key, _default)

# Giá trị cho phép của từng khoá (None = số nguyên dương bất kỳ)
_HOP_LE = {
    "SIZE": ("0.6B", "4B", "8B"),
    "BACKEND": ("cuda", "vulkan", "cpu"),
    "LISTEN_HOST": None,
    "EMBED_PORT": None,
    "RERANK_PORT": None,
    "EMBED_DEVICE": ("gpu", "cpu"),
    "RERANK_DEVICE": ("gpu", "cpu"),
    "GPU_LAYERS": None,
    "CPU_THREADS": None,
    "CONTEXT": None,
    "CHAY_SERVER": ("ca_hai", "rerank", "embed"),
}
for _key, _allowed in _HOP_LE.items():
    if _key not in C:
        fail(f'Máy "{MAY}" thiếu khoá "{_key}" trong CAU_HINH_MAY.')
    _val = C[_key]
    if _key == "LISTEN_HOST":
        if not isinstance(_val, str) or not _val.strip():
            fail('"LISTEN_HOST" phải là chuỗi, ví dụ "127.0.0.1" hoặc "0.0.0.0".')
    elif _allowed is not None:
        if _val not in _allowed:
            fail(f'"{_key}" = {_val!r} không hợp lệ. Chọn một trong: {", ".join(_allowed)}.')
    elif not isinstance(_val, int) or _val < 0:
        fail(f'"{_key}" = {_val!r} phải là số nguyên >= 0.')
if C["EMBED_PORT"] == C["RERANK_PORT"]:
    fail('"EMBED_PORT" và "RERANK_PORT" phải khác nhau.')
# Tên các server sẽ chạy trên máy này (khoá 11 "CHAY_SERVER")
RUN_NAMES = {"ca_hai": ("embed", "rerank"), "rerank": ("rerank",), "embed": ("embed",)}[C["CHAY_SERVER"]]

if C["BACKEND"] == "cpu":
    for _key, _name in (("EMBED_DEVICE", "embed"), ("RERANK_DEVICE", "rerank")):
        if _name in RUN_NAMES and C[_key] == "gpu":
            fail(f'"BACKEND" = "cpu" (bản llama.cpp không có GPU) nhưng "{_key}" = "gpu". '
                 f'Đặt "{_key}": "cpu", hoặc đổi BACKEND sang "cuda"/"vulkan" rồi chạy lại setup.py.')

SIZE = C["SIZE"]

# -----------------------------------------------------------------------------
# 2. Đường dẫn
# -----------------------------------------------------------------------------
ROOT = Path(__file__).resolve().parents[2]         # thư mục dự án (scripts\model_servers\ -> lên 2 cấp)
TOOLS = ROOT / "tools"
LLAMA_DIR = TOOLS / "llama.cpp"                    # llama-server.exe + các tệp .dll
LLAMA_SRC = TOOLS / "llama.cpp-src"                # mã nguồn llama.cpp: chỉ cần khi chuyển reranker sang GGUF
SERVER_EXE = LLAMA_DIR / "llama-server.exe"
VERSION_FILE = LLAMA_DIR / "VERSION.txt"           # ghi tên bản llama.cpp đã tải (vd b7400)
MODELS = ROOT / "models"
LOGS = ROOT / "logs"

EMBED_MODEL = MODELS / f"Qwen3-Embedding-{SIZE}-Q8_0.gguf"
RERANK_MODEL = MODELS / f"Qwen3-Reranker-{SIZE}-Q8_0.gguf"

# Hai server: tên (dùng đặt tên tệp log/pid), cổng, tệp model, cờ riêng của llama-server
#   --embedding --pooling last : bật /v1/embeddings, lấy vector của token cuối
#                                (đúng cách Qwen3-Embedding được huấn luyện)
#   --reranking                : bật /v1/rerank (mẫu prompt yes/no nằm sẵn trong GGUF)
#   device                     : "gpu" | "cpu" (EMBED_DEVICE / RERANK_DEVICE)

#
# ALL_SERVERS : cả hai server – stop.py dùng danh sách này để luôn tắt hết, kể cả server
#               đã chạy từ trước khi đổi "CHAY_SERVER".
# SERVERS     : chỉ các server được chọn ở khoá 11 "CHAY_SERVER" – setup.py/start.py dùng.
ALL_SERVERS = [
    {"name": "embed", "port": C["EMBED_PORT"], "model": EMBED_MODEL, "device": C["EMBED_DEVICE"],
     "extra": ["--embedding", "--pooling", "last"]},
    {"name": "rerank", "port": C["RERANK_PORT"], "model": RERANK_MODEL, "device": C["RERANK_DEVICE"],
     "extra": ["--reranking"]},
]
SERVERS = [srv for srv in ALL_SERVERS if srv["name"] in RUN_NAMES]


def pid_file(name: str) -> Path:
    """logs\\<tên>-server.pid – nằm ngay trong logs\\ (KHÔNG theo ngày) để stop.py luôn tìm thấy."""
    return LOGS / f"{name}-server.pid"


def log_file(name: str) -> Path:
    """
    Nhật ký llama-server: logs\\<ngày khởi động>\\<tên>-server.log, ví dụ
    logs\\2026-12-18\\rerank-server.log (cùng thư mục ngày với log của chatbot).
    Server chạy nhiều ngày thì vẫn ghi vào tệp của ngày khởi động.
    """
    day_dir = LOGS / date.today().isoformat()
    day_dir.mkdir(parents=True, exist_ok=True)
    return day_dir / f"{name}-server.log"


def print_config() -> None:
    """In cấu hình đang dùng, để chắc chắn đã chọn đúng máy trước khi chạy."""
    print(f'Cấu hình: máy "{MAY}" (sửa ở scripts\\model_servers\\config.py)')
    for key in _HOP_LE:
        print(f"   {key:<14}= {C[key]}")


# -----------------------------------------------------------------------------
# 3. Hàm nhỏ
# -----------------------------------------------------------------------------
def read_api_key() -> str:
    """Khoá API: lấy API_KEY trong cấu hình, để trống thì đọc EMBED_API_KEY trong .env."""
    if cfg.API_KEY.strip():
        return cfg.API_KEY.strip()
    env_file = ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            if key.strip() == "EMBED_API_KEY":
                # bỏ chú thích cuối dòng và dấu ngoặc nếu có: EMBED_API_KEY="abc"  # ...
                value = value.split(" #", 1)[0].strip().strip('"').strip("'")
                if value:
                    return value
    fail("Thiếu khoá API: đặt EMBED_API_KEY trong .env, hoặc điền API_KEY "
         "trong scripts\\model_servers\\config.py (BƯỚC 3).")
    return ""  # không tới được (fail đã thoát), chỉ để trình soạn thảo khỏi báo


def process_name(pid: int) -> str | None:
    """Tên chương trình đang chạy với số tiến trình (PID) này, hoặc None nếu không còn.

    Dùng lệnh có sẵn của Windows: tasklist /FI "PID eq 1234" /FO CSV /NH
    Kết quả dạng:  "llama-server.exe","1234","Console","1","50.000 K"
    """
    out = subprocess.run(
        ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
        capture_output=True, text=True, encoding="oem", errors="replace",
    ).stdout
    for row in csv.reader(io.StringIO(out)):
        if len(row) >= 2 and row[1] == str(pid):
            return row[0]
    return None


def running_server_pid(name: str) -> int | None:
    """PID của server `name` nếu nó ĐANG chạy (đọc logs\\<name>-server.pid).

    Kiểm tra thêm tên tiến trình là llama-server: Windows có thể cấp lại số PID cũ
    cho một chương trình khác sau khi server đã tắt.
    """
    pf = pid_file(name)
    if not pf.exists():
        return None
    try:
        pid = int(pf.read_text(encoding="utf-8-sig", errors="ignore").strip())
    except ValueError:
        return None
    pname = process_name(pid)
    if pname and pname.lower().startswith("llama-server"):
        return pid
    return None
