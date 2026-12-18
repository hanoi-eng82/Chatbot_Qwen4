# Chatbot hỏi đáp tài liệu nội bộ

Chatbot chạy hoàn toàn trong mạng nội bộ, trả lời câu hỏi dựa trên:

- **Tài liệu** trong thư mục `Documents/` (Word, PDF scan có OCR tiếng Việt, Excel), có ghi nguồn `[1]`, `[2]` (tên tệp, trang/sheet).
- **Dữ liệu SQL Server**: chatbot tự viết câu SELECT chỉ-đọc (được JOIN, tối đa 5 câu mỗi câu hỏi). Thêm CSDL có sẵn của bạn: [mục 10.7](docs/HUONG_DAN.md#107-thêm-csdl-khác-đã-có-sẵn-cho-chatbot).

Chatbot nhớ ngữ cảnh hội thoại (10 lượt gần nhất + tóm tắt phần cũ) và lưu hội thoại vào SQL Server. Có thể dùng qua giao diện web, dòng lệnh, REST API, Open WebUI, hoặc trang "Trò chuyện" của app desktop.

**Tài liệu đầy đủ: [docs/HUONG_DAN.md](docs/HUONG_DAN.md)** (cài đặt từng bước, API, app desktop, triển khai, tinh chỉnh, xử lý lỗi).

Vector hoá tài liệu hàng loạt bằng máy Linux (embedding chỉ CPU + Qdrant Docker): [docs/HUONG_DAN_EMBEDDING_LINUX.md](docs/HUONG_DAN_EMBEDDING_LINUX.md).

## Kiến trúc

```
                 ┌──────────────── máy chạy chatbot ────────────────┐
 Người dùng ───▶ │  chatbot ui (7860) / chatbot api (8090)          │
 App desktop ──▶ │     │                                             │
 Open WebUI ───▶ │     ├─▶ Qdrant (data/qdrant)  ◀── chatbot ingest ◀── Documents/
                 │     ├─▶ SQL Server: CSDL nghiệp vụ (chatbot_reader, chỉ đọc)
                 │     └─▶ SQL Server: CSDL Chatbot (lưu hội thoại, chatbot_app)
                 └─────┬───────────────────────┬────────────────────┘
                       ▼                       ▼
     Qwen4 qua Strata (172.16.34.102:8068)   Embedding 8001 + Rerank 8002 (llama-server)
                                             trên máy "local" (0.6B) hoặc "remote" 172.16.34.250 (4B)
```

## Bắt đầu nhanh

Cần: Windows, Python 3.13, ODBC Driver 18, SQL Server + SSMS. Chi tiết từng bước ở [mục 2 của hướng dẫn](docs/HUONG_DAN.md#2-cài-đặt-từ-đầu).

```powershell
# 1. Môi trường ảo + thư viện
py -3.13 -m venv .venv --prompt chatbot
.\.venv\Scripts\python -m pip install --upgrade pip
.\.venv\Scripts\pip install -r requirements.txt

# 2. Cấu hình: chép mẫu rồi điền API_KEY, EMBED_API_KEY, EMBED_TARGET=local|remote
copy .env.example .env

# 3. Server embedding + rerank: sửa CHON_MAY trong scripts\model_servers\config.py rồi
.venv\Scripts\python scripts\model_servers\setup.py     # một lần mỗi máy
.venv\Scripts\python scripts\model_servers\start.py     # mỗi lần bật máy

# 4. SQL Server: mở bằng SSMS, sửa khối ĐIỀN GIÁ TRỊ, bấm F5 (theo thứ tự)
#    (máy thử nghiệm chưa có CSDL nghiệp vụ: trước tiên chạy scripts\demo\create_demo_databases.sql
#     rồi .venv\Scripts\python scripts\demo\seed_demo_data.py để có CSDL mẫu + dữ liệu demo)
#    scripts\sql\01_readonly_user.sql   -> login chỉ-đọc chatbot_reader
#    scripts\sql\02_chat_db.sql         -> CSDL Chatbot lưu hội thoại

# 5. Kiểm tra, nạp tài liệu, chạy
.\.venv\Scripts\Activate.ps1
chatbot check
chatbot ingest
chatbot ui                                   # http://127.0.0.1:7860
chatbot api --host 0.0.0.0 --port 8090       # REST API, tài liệu tại /docs
```

## Cấu trúc

```
├─ docs/HUONG_DAN.md      hướng dẫn chi tiết
├─ docs/HUONG_DAN_EMBEDDING_LINUX.md   vector hoá bằng máy Linux + Qdrant Docker
├─ .env.example           mẫu cấu hình (giải thích từng dòng)
├─ requirements.txt       thư viện; dòng cuối "-e ." cài lệnh chatbot
├─ config/                mô tả bảng/cột SQL cho model (db_descriptions.yaml)
├─ prompts/               lời dặn cho Qwen4 (sửa được, không cần sửa code)
├─ eval/                  bộ câu hỏi đánh giá
├─ scripts/
│  ├─ model_servers/      config.py (chọn máy local/remote), setup.py, start.py, stop.py
│  ├─ sql/                01_readonly_user.sql, 02_chat_db.sql, 03_app_auth_login.sql
│  ├─ demo/               CSDL mẫu + dữ liệu demo để thử hỏi SQL (create_demo_databases.sql, seed_demo_data.py)
│  └─ examples/           call_api.py – ví dụ đầy đủ gọi REST API bằng Python
├─ deploy/linux_embedding/  Docker cho máy Ubuntu: embedding chỉ CPU + Qdrant server
├─ src/chatbot/           mã nguồn (bản đồ module: mục 13 của hướng dẫn)
└─ tests/                 kiểm thử: .\.venv\Scripts\pytest -q
```

Các thư mục `Documents/`, `data/`, `logs/`, `models/`, `tools/`, `.venv/` và tệp `.env` không đưa lên git.
