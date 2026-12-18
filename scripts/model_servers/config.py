"""
=============================================================================
 config.py – CẤU HÌNH cho 3 script chạy server embedding/rerank
=============================================================================
 Đây là tệp DUY NHẤT cần sửa. Ba script đều đọc cấu hình từ đây:

     scripts\\model_servers\\setup.py   tải llama-server.exe + model (MỘT lần mỗi máy)
     scripts\\model_servers\\start.py   chạy server embedding và/hoặc rerank (mỗi lần bật máy)
     scripts\\model_servers\\stop.py    tắt các server đang chạy

 Làm theo thứ tự BƯỚC 1 -> BƯỚC 4 bên dưới. Thường chỉ cần BƯỚC 1 (chọn máy);
 các bước sau đã có giá trị mặc định hợp lý.
=============================================================================
"""

# =============================================================================
# BƯỚC 1 – CHỌN MÁY ĐANG CHẠY SCRIPT
# =============================================================================
# Giá trị là một "tên" trong CAU_HINH_MAY ở BƯỚC 2:
#   "local"  : laptop RTX 2050 4 GB – model 0.6B, chỉ phục vụ chatbot chạy trên chính laptop
#   "remote" : máy để bàn 172.16.34.250 – model 4B, phục vụ máy khác qua mạng
# Khớp với EMBED_TARGET trong .env của máy chạy chatbot (local / remote).
CHON_MAY = "local"


# =============================================================================
# BƯỚC 2 – (tuỳ chọn) SỬA THÔNG SỐ CỦA MÁY ĐÃ CHỌN
# =============================================================================
# Mỗi máy là một dict. Các khoá đánh số theo thứ tự nên cân nhắc:
#
#  1. "SIZE"        Cỡ model Qwen3-Embedding / Qwen3-Reranker.
#                   "0.6B" : nhẹ (~0,6 GB/model), hợp GPU 4 GB.
#                   "4B"   : chính xác hơn (~4,3 GB/model), cần GPU >= 12 GB.
#                   "8B"   : chính xác nhất (~8 GB/model), cần GPU >= 20 GB.
#                   ĐỔI SIZE = đổi model embedding -> phải "chatbot ingest" lại
#                   (vector của các cỡ khác nhau không so sánh được).
#
#  2. "BACKEND"     Bản llama.cpp cần tải (chỉ dùng ở setup):
#                   "cuda"   : card NVIDIA (nhanh nhất).
#                   "vulkan" : card AMD / Intel.
#                   "cpu"    : không có GPU.
#
#  3. "LISTEN_HOST" Server nhận kết nối từ đâu:
#                   "127.0.0.1" : chỉ chính máy chạy server gọi được (an toàn nhất).
#                   "0.0.0.0"   : máy khác trong mạng cũng gọi được (máy remote),
#                                 cần mở tường lửa (start sẽ in lệnh hướng dẫn).
#
#  4. "EMBED_PORT"  Cổng server embedding. Phải khớp LOCAL_/REMOTE_EMBED_URL trong .env
#  5. "RERANK_PORT" Cổng server rerank.    Phải khớp LOCAL_/REMOTE_RERANK_URL trong .env
#
#  6. "EMBED_DEVICE"  Server EMBEDDING chạy bằng gì:   "gpu" | "cpu"
#  7. "RERANK_DEVICE" Server RERANK chạy bằng gì:      "gpu" | "cpu"
#                   "gpu" : dùng card đồ hoạ (cần BACKEND "cuda" hoặc "vulkan").
#                   "cpu" : KHÔNG đụng tới GPU (0 MB VRAM) – khi GPU đã đầy hoặc
#                           dành cho việc khác. Chậm hơn GPU rất nhiều.
#                   Hai server chọn riêng được, ví dụ embedding "gpu" + rerank "cpu".
#                   Đo trên laptop (embedding 0.6B, 32 đoạn ~580 token, 17/12/2026):
#                       gpu, GPU_LAYERS 99 : 2,6 giây   VRAM ~1,4 GB
#                       gpu, GPU_LAYERS 0  : 5,2 giây   VRAM ~0,35 GB  (tiết kiệm VRAM)
#                       cpu                : 91  giây   VRAM 0
#                   Đổi gpu <-> cpu KHÔNG cần nạp lại tài liệu (cùng model, vector như nhau).
#
#  8. "GPU_LAYERS"  Chỉ dùng khi DEVICE = "gpu": số lớp model đặt trong VRAM.
#                   99 = tất cả (nhanh nhất).
#                   0  = model nằm ở RAM, GPU chỉ giúp tính -> tốn ít VRAM nhất (~0,35 GB
#                        với 0.6B) mà vẫn nhanh gấp ~17 lần CPU. Dùng khi GPU gần đầy.
#                   Số ở giữa (ví dụ 14) = chia một phần lên GPU.
#
#  9. "CPU_THREADS" Chỉ dùng khi DEVICE = "cpu": số luồng CPU cho mỗi server.
#                   0 = để llama-server tự chọn (thường tốt nhất).
#                   Đặt số cụ thể để chừa CPU cho việc khác, ví dụ 8. Nếu cả 2 server
#                   đều "cpu" thì tổng số luồng nên <= số luồng của máy.
#
# 10. "CONTEXT"     Số token tối đa của MỘT lần xử lý. Phải lớn hơn đoạn văn dài
#                   nhất (chatbot chia đoạn tối đa ~1000 token).
#                   4096 : mặc định (2 server 0.6B dùng ~2,8 GB VRAM).
#                   8192 : nếu GPU dư bộ nhớ.   2048 : nếu GPU báo thiếu bộ nhớ.
#
# 11. "CHAY_SERVER" Chạy server nào trên máy này:
#                   "ca_hai" : embedding + rerank (mặc định, như trước).
#                   "rerank" : CHỈ rerank. Dùng khi embedding đã chạy chỗ khác, ví dụ
#                              trên Linux 172.16.34.102 (docs\HUONG_DAN_EMBEDDING_LINUX.md):
#                              máy hỏi đáp vẫn cần rerank, nhưng không cần embedding riêng
#                              -> tiết kiệm ~0,7 GB VRAM (0.6B) / ~4,5 GB (4B).
#                   "embed"  : CHỈ embedding (rerank chạy ở máy khác hoặc RERANK_ENABLED=false).
#                   Máy CHỈ NẠP tài liệu (chatbot ingest) mà embedding ở Linux thì không
#                   cần chạy start.py: lúc nạp chatbot KHÔNG dùng rerank.
#                   setup.py chỉ tải model của server được chọn; stop.py luôn tắt cả hai
#                   (kể cả server đã chạy từ trước khi đổi khoá này).
CAU_HINH_MAY = {
    "local": {
        "SIZE": "0.6B",              # 1
        "BACKEND": "cuda",           # 2
        "LISTEN_HOST": "127.0.0.1",  # 3
        "EMBED_PORT": 8001,          # 4
        "RERANK_PORT": 8002,         # 5
        "EMBED_DEVICE": "gpu",       # 6  "gpu" | "cpu"
        "RERANK_DEVICE": "gpu",      # 7  "gpu" | "cpu"
        "GPU_LAYERS": 99,            # 8
        "CPU_THREADS": 0,            # 9  0 = tự chọn
        "CONTEXT": 4096,             # 10
        "CHAY_SERVER": "rerank",     # 11 "ca_hai" | "rerank" | "embed" – embedding đang ở Linux
    },
    "remote": {
        "SIZE": "4B",                # 1
        "BACKEND": "cuda",           # 2
        "LISTEN_HOST": "0.0.0.0",    # 3  máy khác (laptop) gọi vào qua mạng
        "EMBED_PORT": 8001,          # 4
        "RERANK_PORT": 8002,         # 5
        "EMBED_DEVICE": "gpu",       # 6  "gpu" | "cpu"
        "RERANK_DEVICE": "gpu",      # 7  "gpu" | "cpu"
        "GPU_LAYERS": 99,            # 8
        "CPU_THREADS": 0,            # 9  0 = tự chọn
        "CONTEXT": 4096,             # 10
        "CHAY_SERVER": "ca_hai",     # 11 "ca_hai" | "rerank" | "embed"
    },
}


# =============================================================================
# BƯỚC 3 – KHOÁ API (mật khẩu để gọi 2 server)
# =============================================================================
# ""  (để trống) : tự đọc dòng EMBED_API_KEY=... trong tệp .env của dự án.
#                  Nên dùng cách này: phía chatbot cũng đọc đúng dòng đó nên luôn khớp.
# "chuỗi khác"   : dùng đúng chuỗi này (khi máy remote không có tệp .env).
#                  Phải GIỐNG EMBED_API_KEY trong .env của máy chạy chatbot,
#                  nếu không chatbot sẽ bị lỗi 401.
API_KEY = ""


# =============================================================================
# BƯỚC 4 – (ít khi cần đổi) THỜI GIAN CHỜ SERVER NẠP MODEL
# =============================================================================
# start.py chờ tối đa bấy nhiêu giây để mỗi server báo sẵn sàng.
# Đã đo trên laptop (17/12/2026):
#   - lần chạy ĐẦU TIÊN sau khi bật máy: ~90 giây (Windows khởi tạo CUDA lần đầu,
#     log chưa in dòng nào trong lúc đó – không phải lỗi);
#   - các lần sau: ~2 giây.
# Model 4B/8B nạp lâu hơn; nếu hay báo "chưa sẵn sàng" thì tăng lên.
# Báo "chưa sẵn sàng" KHÔNG có nghĩa server hỏng: nó vẫn chạy nền và có thể xong sau đó.
CHO_SAN_SANG_GIAY = 180
