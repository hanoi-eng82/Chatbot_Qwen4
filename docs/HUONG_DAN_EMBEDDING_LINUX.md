# Hướng dẫn vector hoá tài liệu bằng máy Linux 172.16.34.102

Tài liệu này hướng dẫn trọn vẹn cách dùng máy Ubuntu **172.16.34.102** (máy đang chạy Strata/Qwen4) để **nhúng (embedding) tài liệu hàng loạt bằng CPU** và **lưu vector trong Qdrant server (Docker)**, rồi cho chatbot trên các máy Windows dùng chung dữ liệu đó.

Nội dung: cài đặt từng bước, kiểm tra cấu hình hợp lệ, cách các máy phối hợp, cách chép tài liệu, vector hoá lần đầu, cập nhật khi có tài liệu mới/sửa/xoá, nạp tự động, xem từng đoạn, vận hành và xử lý lỗi.

Tài liệu chung của chatbot: [HUONG_DAN.md](HUONG_DAN.md). Bộ tệp chạy trên Linux: thư mục `deploy\linux_embedding\` của dự án.

---

## Mục lục

1. [Tổng quan: các máy phối hợp thế nào](#1-tổng-quan-các-máy-phối-hợp-thế-nào)
2. [Chuẩn bị](#2-chuẩn-bị)
3. [Cài đặt trên máy Linux (bước 1–7)](#3-cài-đặt-trên-máy-linux-bước-17)
4. [Kiểm tra cấu hình Linux có hợp lệ không](#4-kiểm-tra-cấu-hình-linux-có-hợp-lệ-không)
5. [Cấu hình máy Windows nạp tài liệu (bước 8–9)](#5-cấu-hình-máy-windows-nạp-tài-liệu-bước-89)
6. [Chép tài liệu vào thư mục Documents](#6-chép-tài-liệu-vào-thư-mục-documents)
7. [Vector hoá lần đầu](#7-vector-hoá-lần-đầu)
8. [Khi có tài liệu mới, sửa, xoá, đổi tên](#8-khi-có-tài-liệu-mới-sửa-xoá-đổi-tên)
9. [Đổi cách chia đoạn, đổi model, nạp lại toàn bộ](#9-đổi-cách-chia-đoạn-đổi-model-nạp-lại-toàn-bộ)
10. [Nạp tự động hằng đêm](#10-nạp-tự-động-hằng-đêm)
11. [Cấu hình máy hỏi đáp (bước 10)](#11-cấu-hình-máy-hỏi-đáp-bước-10)
12. [Xem từng đoạn (chunk)](#12-xem-từng-đoạn-chunk)
13. [Vận hành máy Linux](#13-vận-hành-máy-linux)
14. [Xử lý lỗi](#14-xử-lý-lỗi)
15. [Tham khảo cấu hình](#15-tham-khảo-cấu-hình)

---

## 1. Tổng quan: các máy phối hợp thế nào

### 1.1. Vì sao làm như vậy

- **GPU máy 102 đã gần đầy** (Strata dùng ~21 GB / 24 GB). Không thể chạy thêm model trên GPU mà không ảnh hưởng Qwen4.
- Máy 102 còn **nhiều CPU và RAM trống** (24 luồng, 125 GB RAM). Model embedding chạy bằng CPU được, chậm hơn GPU nhưng ổn định và không đụng tới Strata.
- Máy chủ có card NVIDIA **còn trống** (máy nhiều card): bật bản GPU bằng một dòng trong `.env` – mục 3, "(Tuỳ chọn) Chạy embedding bằng GPU".
- **Qdrant server** (thay cho thư mục `data/qdrant`) chịu được dữ liệu lớn (có chỉ mục), và nhiều chương trình dùng chung được: vừa nạp tài liệu vừa phục vụ hỏi đáp.

### 1.2. Vai trò từng máy

| Máy | Chạy gì | Lưu gì |
| --- | --- | --- |
| **Linux 172.16.34.102** | Strata/Qwen4 (GPU, có sẵn) · container `chatbot-embed` (embedding, **chỉ CPU**, cổng 8001) · container `chatbot-qdrant` (Qdrant, cổng 6333) | Tệp model GGUF · **toàn bộ vector và nội dung các đoạn** (`~/chatbot-embed/qdrant_storage/`) |
| **Máy nạp** (Windows, khuyên dùng máy remote 172.16.34.250) | `chatbot ingest`: đọc tệp, OCR, chia đoạn, gửi đi nhúng, ghi vào Qdrant | Thư mục `Documents/` (tài liệu gốc) · sổ ghi `data\registry.sqlite` (tệp nào đã nạp) · `data\chunks\*.json` (bản sao các đoạn) · `data\converted\` (bản chữ đã OCR) |
| **Máy hỏi đáp** (Windows; nên chính là máy nạp) | `chatbot ui` / `chatbot api` | Bản sao `Documents/` (để bấm mở tệp gốc trong phần nguồn) · CSDL hội thoại (SQL Server) |
| **Máy rerank** (máy có GPU: laptop hoặc 250) | Server rerank (cổng 8002) – chỉ dùng lúc hỏi. Chạy bằng `scripts\model_servers\start.py` với `"CHAY_SERVER": "rerank"` (chỉ rerank, không chạy embedding thừa – mục 5) | – |

**Khuyên dùng:** máy remote 250 vừa là máy nạp vừa là máy hỏi đáp (luôn bật, giữ `Documents/` một chỗ). Laptop chỉ để thử: laptop ngủ khi gập nắp sẽ làm đứt lượt nạp dài.

### 1.3. Luồng dữ liệu

```
 MÁY NẠP (Windows)                                         LINUX 172.16.34.102
 ─────────────────────────────────────                     ───────────────────────────────────────────
 Documents\ ──► chatbot ingest                              Strata / Qwen4 trên GPU (không đổi)
                 ① tính SHA-256, so với sổ ghi
                 ② đọc tệp + OCR + chia đoạn (CPU máy nạp)
                 ③ văn bản 16 đoạn/lô ──── HTTP :8001 ────▶  chatbot-embed  (Qwen3-Embedding-4B, CPU)
                    ◀──────────────── vector 2560 chiều ───┘
                 ④ vector + nội dung ───── HTTP :6333 ────▶  chatbot-qdrant (lưu, lập chỉ mục)
                 ⑤ ghi sổ ghi + data\chunks\*.json

 MÁY HỎI ĐÁP (Windows)
 ─────────────────────────────────────
 câu hỏi ──► chatbot ui / api
                 ⑥ vector câu hỏi ──────── HTTP :8001 ────▶  chatbot-embed  (hoặc server GPU cùng model trên 250)
                 ⑦ tìm 40 đoạn gần nhất ── HTTP :6333 ────▶  chatbot-qdrant
                 ⑧ rerank ─────────────── HTTP :8002 ────▶  máy có GPU (laptop / 250)
                 ⑨ trả lời ────────────── HTTP :8068 ────▶  Strata / Qwen4
```

Giải thích từng bước:

1. **①** Máy nạp tính mã băm SHA-256 của từng tệp trong `Documents\`. Mã băm trùng với lần nạp thành công trước (lưu trong sổ ghi) → tệp không đổi, bỏ qua. Nhờ vậy mỗi lần chạy chỉ xử lý tệp mới hoặc đã sửa.
2. **②** Phần nặng nhất – đọc PDF/Word/Excel, OCR bản scan, chia đoạn – chạy trên **CPU của máy nạp**, không phải máy Linux. Lý do:
   - **Máy Linux chỉ là dịch vụ "nhận chữ, trả vector".** Hai container trên máy 102 chỉ có llama-server (model embedding) và Qdrant. Chúng nhận văn bản qua HTTP, không có Docling/EasyOCR và không thấy thư mục `Documents\`. Việc đọc tệp nằm trong chương trình `chatbot ingest`, nên chạy ở máy nào gõ lệnh đó, tức là máy nạp Windows.
   - **Vì sao là CPU của máy nạp:** `requirements.txt` cài torch bản CPU (bản torch Windows trên PyPI chỉ có CPU), nên Docling/EasyOCR chạy CPU dù máy nạp có card NVIDIA. Máy nạp có card NVIDIA thì chuyển phần này sang GPU được: [HUONG_DAN.md, mục 7.2, "Đọc PDF/OCR bằng GPU"](HUONG_DAN.md#72-chia-đoạn).
   - **Vì sao không đưa sang máy Linux:** GPU máy 102 đã dành cho Strata (~21/24 GB). OCR bằng CPU máy 102 thì cũng là CPU, chỉ dời tải nặng sang máy đang phục vụ Qwen4. Tách như hiện tại thì máy 102 chỉ gánh phần nhẹ (nhúng), còn phần đọc tệp dùng tài nguyên máy nạp.
   - Chỉ tệp **mới/sửa** mới phải đọc lại (bước ①), nên sau lần nạp đầu, phần này thường rất nhanh. Lần đầu có nhiều PDF scan thì đó là nút thắt: dùng GPU máy nạp như trên, hoặc chia nạp nhiều đợt bằng `--match`.
3. **③** Văn bản các đoạn gửi sang máy Linux theo lô 16 đoạn. Máy Linux chỉ làm một việc: biến văn bản thành vector.
4. **④** Máy nạp ghi vector + nội dung đoạn vào Qdrant trên máy Linux. Thứ tự là "nhúng xong rồi mới xoá đoạn cũ của tệp và ghi đoạn mới", nên nếu nhúng lỗi giữa chừng thì dữ liệu cũ của tệp vẫn còn.
5. **⑤** Ghi kết quả vào sổ ghi (ok hoặc lỗi). Tệp lỗi không làm dừng cả lượt, lần chạy sau tự thử lại.
6. **⑥–⑨** Lúc hỏi: câu hỏi cũng phải được nhúng bằng **cùng model** để so được với vector tài liệu; sau đó tìm trong Qdrant, rerank, đưa cho Qwen4 viết câu trả lời.

### 1.4. Cổng, khoá và chiều kết nối

| Cổng | Dịch vụ (máy) | Ai gọi vào | Khoá |
| --- | --- | --- | --- |
| 8001 | Embedding (Linux) | Máy nạp, máy hỏi đáp | `EMBED_API_KEY` – header `Authorization: Bearer <khoá>` |
| 6333 | Qdrant API + dashboard (Linux) | Máy nạp, máy hỏi đáp, trình duyệt | `QDRANT_API_KEY` – header `api-key: <khoá>` |
| 8002 | Rerank (máy có GPU) | Máy hỏi đáp | **Cũng là** `EMBED_API_KEY` (chatbot dùng chung một khoá cho embedding và rerank) |
| 8068 | Strata (Linux) | Máy hỏi đáp | `API_KEY` |

Mọi kết nối đều **từ máy Windows đi tới**; máy Linux không chủ động gọi ra máy nào.

### 1.5. Bốn thứ bắt buộc phải khớp giữa các máy

| # | Phải khớp | Ở đâu | Sai thì sao |
| --- | --- | --- | --- |
| 1 | Khoá embedding | `EMBED_API_KEY` trong `~/chatbot-embed/.env` (Linux) = `EMBED_API_KEY` trong `.env` chatbot (mọi máy Windows) = khoá server rerank | Lỗi `401` khi nạp / khi hỏi |
| 2 | Khoá Qdrant | `QDRANT_API_KEY` hai bên giống nhau | Lỗi `401 Unauthorized` / "Must provide an API key" |
| 3 | **Model embedding** | `EMBED_MODEL_FILE` (Linux) ↔ `REMOTE_EMBED_MODEL` (Windows) ↔ model của server tạo vector câu hỏi | Tên collection sai (không thấy dữ liệu) hoặc vector không so được (tìm ra kết quả vô nghĩa) |
| 4 | Thư mục tài liệu | Máy hỏi đáp có cùng nội dung `Documents\` với máy nạp | Bấm mở tệp nguồn không được |

Tên collection sinh tự động từ `REMOTE_EMBED_MODEL`: `Qwen3-Embedding-4B` → `docs__qwen3-embedding-4b`. Số chiều vector cho biết model thật sự đang chạy: **4B = 2560**, **0.6B = 1024**.

### 1.6. Khi một máy tắt

| Máy tắt | Ảnh hưởng | Khi bật lại |
| --- | --- | --- |
| Linux 102 | Không nạp được (tệp đang xử lý ghi lỗi); không hỏi được (không tìm được trong Qdrant) | Docker tự chạy lại hai container; chạy lại `chatbot ingest` để nạp các tệp lỗi |
| Máy nạp | Không cập nhật được tài liệu mới; hỏi đáp vẫn chạy bình thường | Chạy `chatbot ingest` |
| Máy rerank | Hỏi vẫn được nhưng có cảnh báo, chất lượng kém hơn (không rerank) | Chạy lại server rerank |

---

## 2. Chuẩn bị

### 2.1. Máy Linux

Thông số đo ngày 17/12/2026:

| Hạng mục | Giá trị | Yêu cầu |
| --- | --- | --- |
| Máy | Dell Precision 7960 Tower, Ubuntu, tài khoản `quan` | – |
| CPU | 24 luồng (`nproc`) | ≥ 8 luồng |
| RAM | 125 GB, còn ~104 GB dùng được | Còn trống ≥ 8 GB (model 4B Q8 ~4,3 GB + bộ đệm) |
| Đĩa | Còn 108 GB (đã dùng 88%) | ≥ 10 GB |
| GPU | RTX 4500 Ada 24 GB, Strata dùng ~21 GB | **Không dùng** |
| Docker | 29.8.1, Compose v5.5.1 | Docker + Compose v2 trở lên |

### 2.2. Máy nạp (Windows)

- Đã cài chatbot theo [HUONG_DAN.md, mục 2](HUONG_DAN.md#2-cài-đặt-từ-đầu) (môi trường ảo, `.env`, `chatbot check` chạy được).
- Có thư mục `Documents\` chứa tài liệu.
- Lần nạp đầu tiên trên máy mới cần Internet để Docling/EasyOCR tải model đọc bố cục và OCR (vài trăm MB).

### 2.3. Tệp cần có trong dự án

```
deploy\linux_embedding\
├─ docker-compose.yml       khai báo 2 container: chatbot-embed (8001, CPU), chatbot-qdrant (6333)
├─ docker-compose.gpu.yml   (tuỳ chọn) bản GPU cho chatbot-embed – chỉ khi có card NVIDIA còn trống
├─ .env.example             mẫu cấu hình: khoá, tên tệp model, số luồng CPU, (tuỳ chọn) GPU
└─ bench_embed.py           đo tốc độ embedding, ước tính thời gian nạp
```

Các tệp này để dòng kiểu Linux (LF). **Đừng đổi sang CRLF**, nếu không khoá trong `.env` có thể dính ký tự thừa và báo `401`.

---

## 3. Cài đặt trên máy Linux (bước 1–7)

Các lệnh bắt đầu bằng `$` gõ trong Terminal của máy Linux (gõ trực tiếp hoặc qua `ssh quan@172.16.34.102` từ PowerShell). Lệnh `PS>` gõ trong PowerShell trên Windows. Khi gõ, bỏ `$ ` / `PS> ` ở đầu.

### Bước 1 – Kiểm tra máy

```bash
$ nproc                                       # số luồng CPU
$ lscpu | grep -E "Model name|Core\(s\) per socket|Thread\(s\) per core"   # số nhân thật
$ free -h                                     # cột "available" >= 8 GB
$ df -h ~                                     # "Avail" >= 10 GB
$ nvidia-smi                                  # GHI LẠI số MiB đang dùng để so ở bước 5
$ docker --version && docker compose version
$ ss -ltn | grep -E ':(8001|6333)\b'          # KHÔNG in gì = hai cổng còn trống
$ groups | grep -w docker || echo "CHƯA có quyền docker"
```

- `CHƯA có quyền docker` → chạy `sudo usermod -aG docker $USER`, đăng xuất rồi đăng nhập lại (hoặc khởi động lại máy).
- Cổng 8001/6333 đã bị chiếm → đổi cổng bên trái trong `ports:` của `docker-compose.yml` (ví dụ `"8011:8080"`) và dùng cổng mới ở mọi chỗ trong tài liệu này.
- Bảo đảm Docker tự chạy khi khởi động máy: `sudo systemctl enable docker`.

### Bước 2 – Chép bộ tệp sang Linux

Trên Windows, tại thư mục dự án:

```powershell
PS> cd "D:\8. Project\AI_chatbot"
PS> scp -r deploy\linux_embedding quan@172.16.34.102:~/chatbot-embed
# Hoặc chép sang 1 thư mục cụ thể như sau
# scp -r deploy\linux_embedding quan@172.16.34.102:/home/quan/Desktop/Project/chatbot
```

Lệnh trên sẽ chép toàn bộ tệp trong thư mục `linux_embeding` vào thư mục `chatbot-embed` hoặc thư mục `chatbot` trong `/home/quan/Desktop/Project/`  

- `scp` có sẵn trên Windows 10/11. Lần đầu sẽ hỏi `Are you sure you want to continue connecting` → gõ `yes`, rồi nhập mật khẩu tài khoản Linux.
- Báo `Connection refused` → máy Linux chưa bật SSH: `sudo apt install -y openssh-server`. Hoặc chép các tệp trong `deploy\linux_embedding\` bằng USB / thư mục chia sẻ vào `~/chatbot-embed/`.
- Chép bằng USB thì tệp `.env.example` bắt đầu bằng dấu chấm, là tệp ẩn: bật hiện tệp ẩn (Ctrl+H trong trình quản lý tệp).

Trên Linux:

```bash
$ cd ~/chatbot-embed
$ mkdir -p models qdrant_storage qdrant_snapshots
$ ls -la                         # thấy: docker-compose.yml  .env.example  bench_embed.py  models/ ...
```

### Bước 3 – Đặt tệp model vào `models/`

**Cách 1 – tải thẳng trên Linux** (~4,3 GB; `-c` cho phép tải tiếp nếu đứt mạng):

```bash
$ cd ~/chatbot-embed
$ wget -c -O models/Qwen3-Embedding-4B-Q8_0.gguf \
    https://huggingface.co/Qwen/Qwen3-Embedding-4B-GGUF/resolve/main/Qwen3-Embedding-4B-Q8_0.gguf
$ ls -lh models/                 # khoảng 4,0–4,3 GB
```

**Cách 2 – chép từ máy remote 250** (khi 250 đã chạy `setup.py` với `CHON_MAY = "remote"`; bảo đảm đúng cùng tệp với server GPU của 250), lưu ý cấu hình phải là `0.0.0.0` để các máy khác còn gọi được api:

```powershell
PS> scp "D:\8. Project\AI_chatbot\models\Qwen3-Embedding-4B-Q8_0.gguf" quan@172.16.34.102:~/chatbot-embed/models/
```

**Chọn 4B hay 0.6B:**

| | Qwen3-Embedding-4B | Qwen3-Embedding-0.6B |
| --- | --- | --- |
| Tệp | `Qwen3-Embedding-4B-Q8_0.gguf` (~4,3 GB) | `Qwen3-Embedding-0.6B-Q8_0.gguf` (~0,6 GB) |
| Số chiều | 2560 | 1024 |
| Chất lượng tìm kiếm | Tốt hơn | Kém hơn |
| Tốc độ trên CPU | Chậm hơn ~6 lần | Nhanh |

Bắt đầu với 4B; nếu `bench_embed.py` (bước 6) cho thời gian nạp quá dài thì đổi 0.6B. Đường dẫn tải bản 0.6B: thay `4B` bằng `0.6B` ở cả hai chỗ trong lệnh `wget`.

### Bước 4 – Điền cấu hình `.env`

```bash
$ cd ~/chatbot-embed
$ cp .env.example .env
$ openssl rand -hex 24           # in một khoá ngẫu nhiên – dùng cho QDRANT_API_KEY
$ nano .env
```

Trong `nano`: sửa bằng bàn phím; **Ctrl+O**, Enter để lưu; **Ctrl+X** để thoát.

| Biến | Giá trị | Giải thích |
| --- | --- | --- |
| `EMBED_API_KEY` | Chép **đúng** `EMBED_API_KEY` trong `.env` của chatbot trên Windows | Máy Windows gửi khoá này khi gọi embedding và rerank |
| `EMBED_MODEL_FILE` | `Qwen3-Embedding-4B-Q8_0.gguf` | Tên tệp trong `models/`, phân biệt hoa thường |
| `EMBED_THREADS` | Số nhân thật trừ 2 (máy 12 nhân × 2 luồng → `10`) | Số luồng llama.cpp dùng. Vượt số nhân thật thường không nhanh hơn |
| `EMBED_CPUS` | Bằng `EMBED_THREADS` | Docker giới hạn container không dùng quá ngần này nhân, chừa phần còn lại cho Strata và hệ thống. Phải ≤ `nproc` |
| `EMBED_CONTEXT` | `4096` | Độ dài tối đa một đoạn (token), giống server trên Windows |
| `QDRANT_API_KEY` | Khoá vừa tạo bằng `openssl` | Sẽ điền giống vào `.env` của chatbot |

Không viết chú thích ở cuối dòng giá trị, không để dấu cách quanh dấu `=`.

Bảo vệ tệp chứa khoá: `chmod 600 .env`.

### Bước 5 – Chạy hai container

```bash
$ cd ~/chatbot-embed
$ docker compose config --quiet && echo "CẤU HÌNH HỢP LỆ"     # kiểm tra trước khi chạy (mục 4.1)
$ docker compose up -d                                        # lần đầu tải 2 image (vài trăm MB)
$ docker compose ps
$ docker compose logs -f embed       # chờ dòng "server is listening on http://0.0.0.0:8080" rồi Ctrl+C
$ nvidia-smi                         # số MiB phải KHÔNG đổi so với bước 1
```

- `up -d`: tạo và chạy nền. Ctrl+C khi xem log **không** tắt container.
- `restart: unless-stopped` trong `docker-compose.yml`: container tự chạy lại khi lỗi và khi khởi động lại máy (trừ khi bạn đã chủ động `docker compose stop`).

### Bước 6 – Đo tốc độ

```bash
$ cd ~/chatbot-embed
$ nano bench_embed.py                # sửa SO_DOAN = số đoạn dự kiến (hiện có ~1.800; "chatbot status" trên Windows cho biết)
$ python3 bench_embed.py
```

Ví dụ kết quả:

```
Lô 1/3:   80.1 giây cho 16 đoạn (~512 token/đoạn, vector 2560 chiều)
Lô 2/3:   79.5 giây cho 16 đoạn (~512 token/đoạn, vector 2560 chiều)
Lô 3/3:   79.2 giây cho 16 đoạn (~512 token/đoạn, vector 2560 chiều)

Trung bình: 4.96 giây/đoạn
Ước tính nhúng 1833 đoạn: 151 phút (~2.5 giờ)
```

Với `1833` đoạn cần embeding thì máy tính `24 luồng, 125 GB RAM` chạy hoàn toàn trên CPU mất 2.5 tiếng mới hoàn thành  

```
Lô 1/3:    0.8 giây cho 16 đoạn (~512 token/đoạn, vector 2560 chiều)
Lô 2/3:    0.8 giây cho 16 đoạn (~512 token/đoạn, vector 2560 chiều)
Lô 3/3:    0.8 giây cho 16 đoạn (~512 token/đoạn, vector 2560 chiều)

Trung bình: 0.05 giây/đoạn
Ước tính nhúng 1833 đoạn: 2 phút (~0.0 giờ)
```
Với `1833` đoạn cần embeding thì máy tính `GPU RTX 4500 ada Generation 24GB VRAM` chạy hoàn toàn trên GPU mất 2 phút

- `vector 2560 chiều` → đúng model 4B (0.6B là 1024).
- **Tìm số luồng tốt nhất:** đổi `EMBED_THREADS` và `EMBED_CPUS` (ví dụ 8, 10, 12) → `docker compose up -d` (chỉ tạo lại container embedding, Qdrant không bị ảnh hưởng) → chạy lại `bench_embed.py`. Chọn số cho kết quả nhanh nhất mà Strata vẫn trả lời bình thường.
- Đây chỉ là thời gian **embedding**. Tổng thời gian `chatbot ingest` còn cộng thêm phần đọc tệp + OCR trên máy nạp (PDF scan ~25 giây/trang trên CPU).

### Bước 7 – Tường lửa

```bash
$ sudo ufw status
```

- `Status: inactive` → không cần làm gì.
- `Status: active` → chỉ cho mạng nội bộ 172.16.x.x gọi vào:
  ```bash
  $ sudo ufw allow from 172.16.0.0/16 to any port 8001 proto tcp
  $ sudo ufw allow from 172.16.0.0/16 to any port 6333 proto tcp
  ```

Kiểm tra từ Windows:

```powershell
PS> Test-NetConnection 172.16.34.102 -Port 8001      # TcpTestSucceeded : True
PS> Test-NetConnection 172.16.34.102 -Port 6333      # TcpTestSucceeded : True
```

Trình duyệt trên Windows: `http://172.16.34.102:8001/health` hiện `{"status":"ok"}`; `http://172.16.34.102:6333/dashboard` mở được trang Qdrant.

### (Tuỳ chọn) Chạy embedding bằng GPU

Mặc định embedding chạy **CPU** vì card duy nhất của máy 102 đã dành cho Strata. Khi máy chủ có card NVIDIA **còn trống** (máy nhiều card, hoặc thêm card mới), dùng bản GPU sẽ nhanh hơn nhiều lần.

> **Không bật trên card đang chạy Strata.** Model 4B cần thêm khoảng 5–7 GB VRAM (ước tính: ~4,3 GB model + bộ đệm xử lý lô; đo thật bằng `nvidia-smi` sau khi chạy). Card thiếu bộ nhớ thì container không lên được, hoặc tệ hơn là chiếm phần VRAM Strata cần.

**Cách hoạt động.** Thư mục có thêm tệp `docker-compose.gpu.yml`. Tệp này **ghi đè** dịch vụ `embed` của `docker-compose.yml`: đổi image sang bản CUDA, cấp một card NVIDIA cho container, đưa model lên GPU. Tên dịch vụ (`embed`), container (`chatbot-embed`), cổng 8001, khoá đều giữ nguyên, nên phía Windows **không phải sửa gì** và mọi lệnh khác trong tài liệu dùng y như cũ. Bật/tắt bằng một dòng `COMPOSE_FILE` trong `.env`: Docker Compose tự đọc dòng này để biết dùng những tệp nào.

**G1. Chọn card còn trống:**

```bash
$ nvidia-smi --query-gpu=index,name,memory.used,memory.total --format=csv
index, name, memory.used [MiB], memory.total [MiB]
0, NVIDIA RTX 4500 Ada Generation, 21166 MiB, 24570 MiB      <- Strata, KHÔNG dùng
1, NVIDIA RTX A4000, 0 MiB, 16376 MiB                         <- còn trống, dùng card này
$ nvidia-smi -L                     # mã UUID từng card (dùng thay số thứ tự nếu muốn cố định)
```

Ghi lại **số `index`** của card trống (ví dụ `1`) và driver (`nvidia-smi`, góc trên: `Driver Version`).

**G2. Kiểm tra Docker dùng được GPU** (cần NVIDIA Container Toolkit):

```bash
$ docker run --rm --gpus all ubuntu nvidia-smi -L
```

- In ra danh sách card → đã có, sang G3.
- Báo `could not select device driver "" with capabilities: [[gpu]]` → chưa có. Cài (cần quyền sudo):

  ```bash
  $ curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey | sudo gpg --dearmor -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg
  $ curl -s -L https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list \
      | sed 's#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#g' \
      | sudo tee /etc/apt/sources.list.d/nvidia-container-toolkit.list
  $ sudo apt-get update && sudo apt-get install -y nvidia-container-toolkit
  $ sudo nvidia-ctk runtime configure --runtime=docker
  $ sudo systemctl restart docker
  ```

  `systemctl restart docker` **khởi động lại mọi container** trên máy. Nếu Strata chạy trong Docker thì Qwen4 sẽ gián đoạn vài phút, nên làm ngoài giờ. (Strata đang dùng GPU qua Docker thì nhiều khả năng toolkit đã có sẵn.)

**G3. Sửa `~/chatbot-embed/.env`** (mục 6 của `.env.example`; tệp `.env` tạo từ bản cũ thì chép thêm khối này vào cuối):

```ini
COMPOSE_FILE=docker-compose.yml:docker-compose.gpu.yml
EMBED_GPU_ID=1
EMBED_GPU_LAYERS=99
EMBED_GPU_IMAGE=ghcr.io/ggml-org/llama.cpp:server-cuda
```

| Biến | Ý nghĩa |
| --- | --- |
| `COMPOSE_FILE` | Có dòng này (không có `#` ở đầu) = dùng bản GPU. Hai tệp cách nhau dấu `:`. Xoá dòng / thêm `#` = quay lại CPU |
| `EMBED_GPU_ID` | Card dùng cho embedding: `index` ở G1 (`0`, `1`...) hoặc UUID `GPU-...`. Container chỉ thấy đúng card này |
| `EMBED_GPU_LAYERS` | Số lớp model đặt trên GPU. `99` = tất cả (nhanh nhất). Card thiếu bộ nhớ thì giảm (ví dụ `20`): phần còn lại chạy CPU |
| `EMBED_GPU_IMAGE` | `...:server-cuda` (CUDA 12, chạy với driver ≥ 525 – an toàn nhất) hoặc `...:server-cuda13` (driver ≥ 580) |

`EMBED_THREADS`, `EMBED_CPUS` vẫn có hiệu lực nhưng ít quan trọng (CPU gần như rảnh khi chạy GPU). Model, khoá, `EMBED_CONTEXT` dùng chung với bản CPU.

**G4. Kiểm tra cấu hình rồi chạy:**

```bash
$ cd ~/chatbot-embed
$ docker compose config --quiet && echo "CẤU HÌNH HỢP LỆ"
$ docker compose config | grep -E "image:|device_ids|-ngl" -A1     # phải thấy server-cuda, đúng card, -ngl 99
$ docker compose up -d               # tải image CUDA (~2–3 GB) lần đầu; tự thay container embed CPU -> GPU
$ docker compose logs embed | grep -Ei "CUDA0|offloaded|listening|error"
$ nvidia-smi                         # card EMBED_GPU_ID tăng thêm vài GB; card của Strata KHÔNG đổi
```

Đúng khi log có dòng dạng `offloaded 37/37 layers to GPU` (số lớp tuỳ model) và `server is listening`. Qdrant không bị khởi động lại.

**G5. So tốc độ** bằng `python3 bench_embed.py` (bước 6). Nạp hàng loạt dùng bản nào nhanh hơn thì giữ bản đó.

**Quay lại CPU:** thêm `#` ở đầu dòng `COMPOSE_FILE` → `docker compose up -d` (container embed được tạo lại bằng bản CPU) → `nvidia-smi` thấy card được trả lại.

**Dừng bản đang chạy và chuyển CPU ↔ GPU** (chi tiết):

Trước khi chuyển:

- **Không để `chatbot ingest` chạy** trong lúc chuyển (xem trên máy nạp; tạm tắt task nạp hằng đêm nếu trùng giờ). Đang nạp mà embedding tắt thì các tệp đang xử lý bị ghi lỗi; lần nạp sau tự làm lại, không mất dữ liệu.
- Máy hỏi đáp đang dùng embedding của máy 102 thì câu hỏi trong lúc chuyển (vài chục giây đến vài phút, lần đầu lâu hơn vì tải image CUDA) sẽ báo lỗi embedding. Nên làm lúc ít người dùng.

**Cách 1 – chỉ dừng embedding, Qdrant vẫn chạy (khuyên dùng):**

```bash
$ cd ~/chatbot-embed
$ docker compose ps                        # xem đang chạy gì: chatbot-embed, chatbot-qdrant
$ docker inspect -f '{{.Config.Image}}' chatbot-embed     # bản đang chạy: ...:server = CPU, ...:server-cuda = GPU

$ docker compose stop embed                # 1. dừng container embedding
$ docker compose rm -f embed               # 2. xoá container đã dừng (KHÔNG xoá model, KHÔNG đụng Qdrant)

$ nano .env                                # 3. bỏ dấu # ở dòng COMPOSE_FILE (sang GPU)
                                           #    hoặc thêm # (về CPU); lưu: Ctrl+O, Enter, Ctrl+X
$ grep -n "^COMPOSE_FILE" .env             #    sang GPU: phải in ra dòng đó; về CPU: không in gì
$ docker compose config --quiet && echo "CẤU HÌNH HỢP LỆ"

$ docker compose up -d embed               # 4. tạo + chạy container embed theo bản mới
$ docker compose ps                        # chatbot-embed "Up"; chatbot-qdrant vẫn "Up" từ trước
$ docker inspect -f '{{.Config.Image}}' chatbot-embed     # sang GPU phải là ...:server-cuda
$ docker compose logs -f embed             # 5. chờ "offloaded N/N layers to GPU" và
                                           #    "server is listening", rồi Ctrl+C
$ nvidia-smi                               # 6. GPU: card EMBED_GPU_ID tăng vài GB, card Strata không đổi
                                           #    CPU: card EMBED_GPU_ID trở về như trước
$ curl -s http://127.0.0.1:8001/health     # {"status":"ok"}
```

| Lệnh | Làm gì | Có xoá dữ liệu không |
| --- | --- | --- |
| `docker compose stop embed` | Dừng container (vẫn còn, chạy lại được bằng `start`) | Không |
| `docker compose rm -f embed` | Xoá container **đã dừng**. Model nằm ở `models/` trên máy Linux, không nằm trong container | Không |
| `docker compose up -d embed` | Đọc lại `.env` + các tệp compose, tạo container mới đúng cấu hình rồi chạy nền | Không |

Bước 1–2 không bắt buộc: chỉ cần sửa `.env` rồi `docker compose up -d`, Compose cũng tự thay container. Dừng và xoá trước thì chắc chắn container cũ đã tắt (trả lại cổng 8001 và CPU/GPU) trước khi container mới chạy, dễ theo dõi từng bước hơn.

> **Không dùng `docker compose start` hay `restart` để chuyển bản.** Hai lệnh này chạy lại **container cũ với cấu hình cũ**: sửa `.env` xong mà dùng chúng thì vẫn là bản cũ. Muốn áp dụng thay đổi trong `.env` hay tệp compose thì luôn dùng `docker compose up -d`.

**Cách 2 – dừng hẳn cả embedding lẫn Qdrant** (ví dụ cần bảo trì máy, sao lưu `qdrant_storage/`):

```bash
$ cd ~/chatbot-embed
$ docker compose down                      # dừng + xoá 2 container và mạng nội bộ của chúng
$ nano .env                                # sửa dòng COMPOSE_FILE như Cách 1
$ docker compose config --quiet && echo "CẤU HÌNH HỢP LỆ"
$ docker compose up -d                     # tạo lại cả 2 container
$ docker compose ps
```

- `down` **không xoá dữ liệu**: vector và nội dung đoạn nằm ở thư mục `qdrant_storage/` trên máy Linux, model ở `models/`. Container chỉ là "vỏ chạy", tạo lại lúc nào cũng được.
- Trong lúc Qdrant dừng, cả nạp lẫn hỏi đáp đều không chạy được.
- Sau `down`, máy khởi động lại cũng **không** tự chạy container cho tới khi bạn `docker compose up -d`.

**Kiểm tra từ Windows sau khi chuyển:** `chatbot check` → dòng Embedding và Qdrant `[ OK ]`; thử một câu hỏi. Vector không đổi khi đổi CPU ↔ GPU (cùng model), không cần nạp lại.

Lưu ý:

- **Đổi CPU ↔ GPU không cần nạp lại tài liệu**: cùng tệp model, vector như nhau.
- Một server embedding chỉ cần **một** card. Máy có nhiều card trống thì vẫn chọn một card cho embedding, các card còn lại để dành việc khác.
- Lỗi thường gặp khi chạy bản GPU: mục 14 (các dòng có chữ "GPU").

---

## 4. Kiểm tra cấu hình Linux có hợp lệ không

Chạy lần lượt các mục dưới đây trong `~/chatbot-embed`. Mọi mục **đạt** thì cấu hình Linux hợp lệ.

### 4.1. Tệp cấu hình

```bash
$ docker compose config --quiet && echo "CẤU HÌNH HỢP LỆ"
```

| Kết quả | Nghĩa | Sửa |
| --- | --- | --- |
| `CẤU HÌNH HỢP LỆ` | Cú pháp đúng, đủ biến bắt buộc | – |
| `required variable EMBED_API_KEY is missing a value: Hay dien EMBED_API_KEY trong .env` | Biến đó trống / chưa có `.env` | Điền vào `.env` (bước 4) |
| `yaml: line ...` | `docker-compose.yml` bị sửa sai cú pháp | Chép lại tệp gốc từ dự án |

Không dùng `docker compose config` không có `--quiet` khi có người đứng cạnh: lệnh đó in ra cả khoá.

Kiểm tra thêm bằng mắt:

```bash
$ ls -lh models/$(grep ^EMBED_MODEL_FILE= .env | cut -d= -f2)   # phải thấy tệp ~4 GB, không báo "No such file"
$ grep -c $'\r' .env                                            # phải in 0 (không có ký tự CRLF)
```

`grep -c $'\r'` in số khác 0 → tệp có dòng kiểu Windows. Sửa: `sed -i 's/\r$//' .env docker-compose.yml`.

### 4.2. Container chạy ổn định

```bash
$ docker compose ps
$ docker inspect -f '{{.Name}} restart={{.RestartCount}} status={{.State.Status}}' chatbot-embed chatbot-qdrant
```

**Đạt:** cả hai `running`, `restart=0` (hoặc không tăng sau vài phút).

**Không đạt:** `restarting`, hoặc `RestartCount` tăng dần → container khởi động rồi chết liên tục; xem log mục 4.3.

### 4.3. Nhật ký khởi động

```bash
$ docker compose logs embed | grep -E "n_embd|file type|n_threads|listening|error|failed"
$ docker compose logs qdrant | grep -Ei "listening|error"
```

| Thấy | Nghĩa |
| --- | --- |
| `n_embd = 2560` (0.6B: 1024) | Model nạp đúng |
| `file type = Q8_0` | Đúng bản nén Q8_0 |
| `n_threads = 10` (số bạn đặt) | Số luồng đã nhận |
| `server is listening on http://0.0.0.0:8080` | Server embedding sẵn sàng |
| `failed to open` / `failed to load model` | Sai tên tệp hoặc tệp tải dở → kiểm tra `EMBED_MODEL_FILE`, tải lại (`wget -c`) |
| Qdrant: `Qdrant HTTP listening on 6333` | Qdrant sẵn sàng |

### 4.4. Dịch vụ trả lời đúng và có khoá bảo vệ

```bash
$ EK=$(grep ^EMBED_API_KEY= .env | cut -d= -f2); QK=$(grep ^QDRANT_API_KEY= .env | cut -d= -f2)

$ curl -s http://127.0.0.1:8001/health
# Đạt: {"status":"ok"}

$ curl -s -o /dev/null -w "%{http_code}\n" -H "Content-Type: application/json" \
    -d '{"input":"thử"}' http://127.0.0.1:8001/v1/embeddings
# Đạt: 401  (không có khoá thì bị từ chối)

$ curl -s -H "Authorization: Bearer $EK" -H "Content-Type: application/json" \
    -d '{"input":"thử"}' http://127.0.0.1:8001/v1/embeddings | python3 -c "import sys,json;print(len(json.load(sys.stdin)['data'][0]['embedding']))"
# Đạt: 2560  (0.6B: 1024)

$ curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:6333/collections
# Đạt: 401  (Qdrant bắt buộc khoá)

$ curl -s -H "api-key: $QK" http://127.0.0.1:6333/collections
# Đạt: {"result":{"collections":[...]},"status":"ok",...}
```

### 4.5. Không ảnh hưởng Strata

```bash
$ nvidia-smi --query-gpu=memory.used --format=csv     # bằng số ghi ở bước 1
$ docker stats --no-stream chatbot-embed chatbot-qdrant
```

- VRAM không đổi → không đụng GPU. (Bản GPU: chỉ card `EMBED_GPU_ID` tăng; card của Strata phải không đổi.)
- Khi đang nạp, `CPU %` của `chatbot-embed` tối đa khoảng `EMBED_CPUS × 100%` (10 nhân → ~1000%). Lúc nghỉ gần 0%.
- Thử hỏi Qwen4 trong lúc đang nạp: thấy chậm rõ rệt thì giảm `EMBED_THREADS`/`EMBED_CPUS` hoặc chỉ nạp vào ban đêm.

### 4.6. Bảng tóm tắt

| # | Kiểm tra | Đạt khi |
| --- | --- | --- |
| 1 | `docker compose config --quiet` | Không báo lỗi |
| 2 | Tệp model | Có trong `models/`, ~4 GB (4B) |
| 3 | `.env` | Không có CRLF; `EMBED_CPUS` ≤ `nproc` |
| 4 | `docker compose ps` | 2 container `running`, không restart liên tục |
| 5 | Log embed | `n_embd = 2560`, `server is listening` |
| 6 | `/health` | `{"status":"ok"}` |
| 7 | Gọi không khoá | 8001 và 6333 đều trả `401` |
| 8 | Gọi có khoá | Vector 2560 chiều; Qdrant trả danh sách collection |
| 9 | `nvidia-smi` | VRAM không đổi |
| 10 | Từ Windows | `Test-NetConnection` cổng 8001, 6333 → `True` |

---

## 5. Cấu hình máy Windows nạp tài liệu (bước 8–9)

### Bước 8 – Sửa `.env` của chatbot

Trên máy nạp, mở `.env` của chatbot (`notepad "D:\8. Project\AI_chatbot\.env"`) và sửa các dòng sau (dòng nào chưa có thì thêm):

```ini
# --- Embedding: dùng máy Linux ---
EMBED_TARGET=remote
REMOTE_EMBED_URL=http://172.16.34.102:8001/v1
REMOTE_EMBED_MODEL=Qwen3-Embedding-4B
EMBED_API_KEY=<giống EMBED_API_KEY trên Linux>

# --- Rerank: máy có GPU (chỉ dùng lúc hỏi) ---
REMOTE_RERANK_URL=http://172.16.34.250:8002/v1
REMOTE_RERANK_MODEL=Qwen3-Reranker-4B

# --- Qdrant server trên Linux ---
QDRANT_URL=http://172.16.34.102:6333
QDRANT_API_KEY=<giống QDRANT_API_KEY trên Linux>
```

| Biến | Ghi chú |
| --- | --- |
| `EMBED_TARGET=remote` | Dùng bộ biến `REMOTE_*` (bộ `LOCAL_*` giữ nguyên để quay lại khi cần) |
| `REMOTE_EMBED_MODEL` | Đúng model của `EMBED_MODEL_FILE` trên Linux, viết như trên (`Qwen3-Embedding-4B` hoặc `Qwen3-Embedding-0.6B`). Quyết định tên collection |
| `REMOTE_RERANK_URL` / `MODEL` | Máy đang chạy server rerank. Máy nạp là laptop thì có thể dùng `http://127.0.0.1:8002/v1` + `Qwen3-Reranker-0.6B`. Rerank không liên quan tới vector đã lưu, model nào cũng được |
| `QDRANT_URL` | Có giá trị → dùng Qdrant server. Để trống → quay về thư mục `data\qdrant` |

Lưu tệp. Chatbot đang chạy (`ui`/`api`) phải tắt và mở lại mới nhận cấu hình mới.

#### Máy nạp có cần chạy server model (embedding/rerank) không?

**Không.** Khi embedding đã chạy trên Linux, máy nạp chỉ cần chạy `chatbot ingest`:

| Việc | Model cần | Chạy ở đâu | Máy nạp phải chạy `start.py`? |
| --- | --- | --- | --- |
| `chatbot ingest` (nạp tài liệu) | **Chỉ embedding** | Linux `172.16.34.102:8001` | **Không** |
| `chatbot ui` / `api` (hỏi đáp) | Embedding (vector câu hỏi) **+ rerank** | Embedding: Linux (hoặc server GPU cùng model, mục 11). Rerank: máy có GPU | Chỉ khi máy đó **cũng** là máy rerank, và khi đó chỉ chạy rerank |

Vì sao: `chatbot ingest` đọc tệp → chia đoạn → gửi các đoạn sang Linux để nhúng → ghi vào Qdrant. Rerank không có trong quy trình nạp; nó chỉ chấm lại các đoạn tìm được **khi có câu hỏi**.

Theo vai trò của máy Windows:

- **Chỉ nạp, không hỏi:** không chạy server nào. Nếu trước đây đã chạy thì tắt đi để nhả VRAM: `.venv\Scripts\python scripts\model_servers\stop.py`. `chatbot check` báo `Rerank` lỗi là bình thường. Muốn hết báo lỗi: thêm `RERANK_ENABLED=false` vào `.env` của máy này (bật lại nếu sau này dùng máy này để hỏi).
- **Vừa nạp vừa hỏi, rerank chạy ngay trên máy này:** trong `scripts\model_servers\config.py`, khối của máy đang chọn, đặt `"CHAY_SERVER": "rerank"` rồi:

  ```powershell
  .venv\Scripts\python scripts\model_servers\stop.py     # tắt cả hai (kể cả server embedding đang chạy thừa)
  .venv\Scripts\python scripts\model_servers\start.py    # chỉ chạy rerank: in "Bỏ qua server embed ..."
  ```

  Trong `.env`: `REMOTE_RERANK_URL=http://127.0.0.1:8002/v1` và `REMOTE_RERANK_MODEL` đúng cỡ `SIZE` của máy (laptop `Qwen3-Reranker-0.6B`, 250 `Qwen3-Reranker-4B`).
- **Vừa nạp vừa hỏi, rerank ở máy khác (ví dụ 250):** không chạy server nào trên máy này; `REMOTE_RERANK_URL=http://172.16.34.250:8002/v1`.

Lưu ý: model rerank **không** cần khớp với model embedding (rerank không đụng tới vector đã lưu), nên laptop dùng rerank 0.6B trong khi Linux nhúng bằng 4B vẫn được.

### Bước 9 – Kiểm tra cấu hình phía Windows

```powershell
PS> cd "D:\8. Project\AI_chatbot"
PS> .\.venv\Scripts\Activate.ps1
PS> chatbot check
```

Kết quả hợp lệ:

```
Embedding : Qwen3-Embedding-4B @ http://172.16.34.102:8001/v1  (EMBED_TARGET=remote)
Rerank    : Qwen3-Reranker-4B @ http://172.16.34.250:8002/v1  (bật=True)
Qdrant    : http://172.16.34.102:6333  collection=docs__qwen3-embedding-4b
...
[ OK ] Embedding: {'ok': True, 'model': 'Qwen3-Embedding-4B', 'dim': 2560, 'url': 'http://172.16.34.102:8001/v1'}
[ OK ] Rerank: {...}
[ OK ] Qdrant: {'collection': 'docs__qwen3-embedding-4b', 'points': 0}
```

(Lần đầu, trước khi nạp, dòng Qdrant là `[LỖI] Qdrant: CollectionMissingError: ... chưa có collection ...` – bình thường; `chatbot ingest` sẽ tạo collection.)

Đọc kết quả:

| Thấy | Kết luận |
| --- | --- |
| Embedding `'model': 'Qwen3-Embedding-4B', 'dim': 2560` | Hợp lệ: tên model và số chiều khớp nhau |
| `'model': 'Qwen3-Embedding-0.6B', 'dim': 2560` (hoặc `4B` + `1024`) | **Không hợp lệ**: `REMOTE_EMBED_MODEL` ghi khác model đang chạy trên Linux → sửa `REMOTE_EMBED_MODEL` |
| Qdrant `chưa có collection ...` hoặc `'points': 0` | Bình thường lần đầu (chưa nạp). Đã nạp rồi mà vẫn thấy: đọc `Collection đang có:` trong thông báo – máy này và máy nạp đang ghi tên model / `QDRANT_URL` khác nhau (mục 14) |
| Embedding `401` / Qdrant `Unauthorized` | Khoá hai bên khác nhau (mục 1.5) |
| `Connection error` / `timed out` | Linux tắt, container dừng, hoặc tường lửa (bước 7) |
| Rerank lỗi | Không ảnh hưởng việc nạp; chỉ cần khi hỏi |

Dòng cảnh báo `Api key is used with an insecure connection` của thư viện Qdrant là bình thường (mạng nội bộ dùng HTTP).

---

## 6. Chép tài liệu vào thư mục Documents

### 6.1. Quy tắc

- Đường dẫn mặc định: `D:\8. Project\AI_chatbot\Documents\` (đổi bằng `DOCS_DIR` trong `.env`).
- **Thư mục cấp 1 = phòng ban**, dùng để lọc khi hỏi ("Chỉ tìm trong"). Ví dụ:
  ```
  Documents\
  ├─ AIX Department\...
  ├─ ECR\...
  └─ QMS Document\...
  ```
  Thư mục con bên dưới tuỳ ý.
- Định dạng được nạp: **`.pdf`, `.docx`, `.xlsx`, `.xlsm`**. Tệp khác bị bỏ qua: `.doc`, `.xls`, `.ppt`... → mở bằng Office rồi "Save As" sang `.docx` / `.xlsx`.
- Tệp tạm của Office (`~$...`) tự bỏ qua. Tệp có mật khẩu sẽ báo lỗi khi nạp.
- **Tên tệp và tên thư mục được đưa vào nội dung đoạn** ("Tài liệu: <tên tệp> (thư mục ...)") và giúp tìm kiếm: đặt tên có nghĩa, có mã tài liệu (ví dụ `QT-IT-01_Quy_trinh_cap_quyen.docx`).
- Ưu tiên bản Word/PDF gốc thay cho bản scan: không phải OCR, nhanh và chính xác hơn.

### 6.2. Cách chép

**Cách 1 – chép tay:** dùng File Explorer kéo thả vào đúng thư mục phòng ban.

**Cách 2 – đồng bộ từ thư mục mạng bằng `robocopy`** (có sẵn trên Windows), chạy trong PowerShell:

```powershell
# Chỉ THÊM / CẬP NHẬT tệp (không xoá gì ở Documents):
PS> robocopy "\\<máy chủ>\<thư mục chia sẻ>\QMS" "D:\8. Project\AI_chatbot\Documents\QMS Document" /E /XO /XF "~$*" /R:1 /W:1

# ĐỒNG BỘ HOÀN TOÀN (tệp đã xoá ở nguồn cũng bị xoá ở Documents):
PS> robocopy "\\<máy chủ>\<thư mục chia sẻ>\QMS" "D:\8. Project\AI_chatbot\Documents\QMS Document" /MIR /XF "~$*" /R:1 /W:1
```

| Tham số | Nghĩa |
| --- | --- |
| `/E` | Chép cả thư mục con |
| `/XO` | Bỏ qua tệp ở nguồn **cũ hơn** tệp đích (chỉ chép tệp mới/đã sửa) |
| `/MIR` | Làm đích giống hệt nguồn, **kể cả xoá** tệp không còn ở nguồn. Gõ nhầm nguồn/đích là mất tệp – kiểm tra kỹ, chạy thử trước với `/L` (chỉ liệt kê, không chép) |
| `/XF "~$*"` | Không chép tệp tạm của Office |
| `/R:1 /W:1` | Tệp đang bị khoá: thử lại 1 lần sau 1 giây rồi bỏ qua |

Mã thoát của `robocopy` từ 0 đến 7 là thành công (1 = có chép tệp); từ 8 trở lên là có lỗi.

**Cách 3 – trỏ thẳng vào thư mục mạng**, không cần chép: `.env` đặt `DOCS_DIR=\\<máy chủ>\<thư mục chia sẻ>`. Tài khoản Windows chạy chatbot phải đọc được thư mục đó (kể cả tài khoản chạy Task Scheduler ở mục 10). Mỗi lần nạp phải đọc lại toàn bộ tệp qua mạng để tính mã băm, nên chậm hơn khi tài liệu nhiều.

Đổi vị trí `Documents` (hoặc `DOCS_DIR`) mà **giữ nguyên cấu trúc thư mục bên trong** thì không phải nạp lại: chatbot nhận diện tệp theo đường dẫn tương đối so với thư mục gốc.

### 6.3. Đồng bộ sang máy hỏi đáp

Chỉ cần khi máy hỏi đáp **khác** máy nạp (nếu cùng một máy thì bỏ qua). Máy hỏi đáp cần bản sao `Documents\` để bấm mở tệp gốc ở phần nguồn và để chạy `chatbot chunks`. Sau mỗi lần nạp, trên máy hỏi đáp chạy:

```powershell
PS> robocopy "\\<máy nạp>\<thư mục chia sẻ Documents>" "D:\8. Project\AI_chatbot\Documents" /MIR /XF "~$*" /R:1 /W:1
```

Máy hỏi đáp **không chạy `chatbot ingest`** (xem quy tắc ở mục 8.1).

---

## 7. Vector hoá lần đầu

### 7.1. Ước tính thời gian

```
Tổng thời gian ≈ (số đoạn × giây/đoạn từ bench_embed.py) + (số trang PDF scan × ~25 giây) + phần đọc DOCX/Excel (nhanh)
```

Ví dụ với tài liệu hiện có (~1.800 đoạn, 31 PDF scan): nếu embedding 2 giây/đoạn → ~1 giờ embedding, cộng thời gian OCR các PDF scan. Nên chạy lần đầu vào cuối ngày.

### 7.2. Chạy

Trên máy nạp:

```powershell
PS> cd "D:\8. Project\AI_chatbot"
PS> .\.venv\Scripts\Activate.ps1
PS> chatbot check                  # bước 9 phải đạt
PS> chatbot ingest
```

- Lần đầu với Qdrant server: collection `docs__qwen3-embedding-4b` chưa có → chatbot tự tạo (đúng số chiều do server embedding báo) rồi nạp **toàn bộ** tài liệu.
- Mỗi tệp hiện một dòng `[số thứ tự/tổng] <đường dẫn>`.
- Máy nạp là laptop: cắm sạc, không gập nắp (laptop ngủ sẽ làm đứt lượt nạp; xem HUONG_DAN.md mục 12.2).
- Muốn thử trước một thư mục nhỏ: `chatbot ingest --match "AIX Department"`.
- `chatbot ui` / `api` vẫn chạy được trong lúc nạp (Qdrant server cho dùng chung). Tài liệu nào nạp xong là hỏi được ngay.

### 7.3. Theo dõi tiến độ

| Ở đâu | Lệnh / cách xem |
| --- | --- |
| Cửa sổ chạy `ingest` | Dòng `[i/N]` cho biết đang ở tệp thứ mấy |
| Linux | `docker stats chatbot-embed` – CPU cao = đang nhúng (Ctrl+C để thoát) |
| Dashboard Qdrant | `http://172.16.34.102:6333/dashboard` → Collections: số điểm (points) tăng dần |

### 7.4. Đọc kết quả

Cuối lượt nạp:

```
Xong trong 4210 giây: nạp 81 tệp (1812 đoạn), bỏ qua 0 tệp không đổi, xoá 0 tệp, lỗi 0 tệp.
```

| Phần | Nghĩa |
| --- | --- |
| `nạp N tệp (M đoạn)` | Tệp mới hoặc đã sửa được nạp lần này |
| `bỏ qua` | Tệp không đổi (mã băm trùng lần nạp thành công trước) |
| `xoá` | Tệp đã biến mất khỏi `Documents\` → đã xoá đoạn trong Qdrant |
| `lỗi` | Kèm danh sách `LỖI <tệp>: <lý do>`; lần chạy sau tự thử lại |

### 7.5. Kiểm tra kết quả

```powershell
PS> chatbot status                                   # số đoạn từng tệp; tệp lỗi đánh dấu [LỖI]
PS> chatbot chunks ""                                # thống kê chia đoạn mọi tệp, cảnh báo rác OCR
PS> chatbot search "áp suất khí nén máy coating" --all
PS> chatbot ask "Quy trình cấp quyền hệ thống gồm những bước nào?"
```

- Dòng đầu của `chatbot status`: `Collection docs__qwen3-embedding-4b: N đoạn, F tệp trong sổ ghi`. Tổng số đoạn của các tệp phải bằng `N`, và bằng số points trên dashboard.
- Chất lượng: chạy `chatbot eval` và so với kết quả cũ (HUONG_DAN.md mục 7.1).

---

## 8. Khi có tài liệu mới, sửa, xoá, đổi tên

### 8.1. Quy tắc vàng: chỉ nạp từ MỘT máy

Sổ ghi `data\registry.sqlite` (tệp nào đã nạp, mã băm bao nhiêu) và `data\chunks\*.json` nằm **trên máy nạp**, không nằm trong Qdrant. Nếu chạy `chatbot ingest` ở máy khác:

- Máy đó không có sổ ghi → nhúng lại **toàn bộ** tài liệu (tốn thời gian, kết quả cuối vẫn đúng vì đoạn cũ bị ghi đè).
- Nếu `Documents\` của máy đó thiếu tệp → các tệp đó **không** bị xoá (máy đó không biết chúng từng được nạp), dữ liệu hai máy lệch nhau.

Đổi máy nạp: chép **cùng lúc** `data\registry.sqlite` và thư mục `data\chunks\` từ máy cũ sang máy mới (cùng vị trí trong dự án), cùng với `Documents\`.

### 8.2. Quy trình chuẩn mỗi khi tài liệu thay đổi

1. Chép / sửa / xoá tệp trong `Documents\` (mục 6).
2. Trên máy nạp: `chatbot ingest` – **không** thêm `--match` để chatbot phát hiện cả tệp bị xoá.
3. Đọc dòng `Xong trong ...`; nếu có lỗi thì xem mục 14.
4. Nếu máy hỏi đáp là máy khác: đồng bộ `Documents\` sang (mục 6.3).
5. Hỏi thử một câu liên quan tài liệu mới để kiểm tra.

Không cần tắt `chatbot ui` / `api`, không cần khởi động lại gì.

### 8.3. Từng tình huống

| Tình huống | Làm gì | Chatbot xử lý thế nào |
| --- | --- | --- |
| **Thêm tài liệu mới** | Chép vào đúng thư mục phòng ban → `chatbot ingest` | Chỉ tệp mới được đọc + nhúng; tệp cũ bỏ qua |
| **Sửa nội dung, ghi đè cùng tên** | Ghi đè tệp → `chatbot ingest` | Mã băm đổi → đọc + nhúng lại tệp đó, đoạn cũ được thay bằng đoạn mới |
| **Thay bản mới có tên khác** (ví dụ `_v2`) | Xoá bản cũ, chép bản mới → `chatbot ingest` | Bản mới được nạp, bản cũ bị xoá khỏi Qdrant. Giữ cả hai thì chatbot có thể trích cả bản cũ (ưu tiên bản có ngày sửa mới hơn khi mâu thuẫn) |
| **Xoá tài liệu** | Xoá tệp → `chatbot ingest` (không `--match`) | Đoạn của tệp bị xoá khỏi Qdrant; dòng kết quả ghi `xoá N tệp` |
| **Đổi tên tệp / chuyển thư mục** | Đổi → `chatbot ingest` | Tệp được nhận diện theo đường dẫn → coi như xoá tệp cũ + thêm tệp mới (nhúng lại tệp đó). Chuyển sang thư mục cấp 1 khác thì phòng ban đổi theo |
| **Chỉ cập nhật một thư mục** | `chatbot ingest --match "ECR"` | Chỉ xét tệp có đường dẫn chứa "ECR". **Không** xoá tệp đã mất – sau đó vẫn nên chạy `chatbot ingest` đầy đủ |
| **Tệp báo lỗi** | Sửa nguyên nhân (mục 14) → `chatbot ingest` | Tệp lỗi không được tính là "đã nạp" nên lần sau tự thử lại |
| **Tệp chỉ đổi ngày sửa, nội dung y nguyên** | Không cần làm gì | Mã băm trùng → bỏ qua |
| **Nạp lại một tệp dù không đổi** | `chatbot ingest --match "<tên tệp>" --force` | Đọc + nhúng lại đúng tệp đó |

### 8.4. Kiểm tra sau khi cập nhật

```powershell
PS> chatbot status                         # tệp mới có trong danh sách, đúng số đoạn
PS> chatbot chunks "<tên tệp mới>"         # xem tệp được chia đoạn thế nào, có rác OCR không
PS> chatbot search "<câu có trong tệp mới>" --all     # đoạn của tệp mới có được chọn không
```

---

## 9. Đổi cách chia đoạn, đổi model, nạp lại toàn bộ

| Việc | Cách làm | Lưu ý |
| --- | --- | --- |
| Đổi `CHUNK_MAX_TOKENS`, `EXCEL_ROWS_PER_CHUNK`, `EXCEL_MAX_CHARS`, `PDF_OCR...` | Sửa `.env` máy nạp → vài tệp: `chatbot ingest --match "<tệp>" --force`; mọi tệp: `chatbot ingest --force` | Thử trước bằng `chatbot chunks "<tệp>" --preview ...` (HUONG_DAN.md mục 7.2) |
| Đổi model embedding (4B ↔ 0.6B) | Linux: đặt tệp model mới, sửa `EMBED_MODEL_FILE`, `docker compose up -d`. Máy nạp **và mọi máy hỏi đáp**: sửa `REMOTE_EMBED_MODEL`. Rồi `chatbot ingest` | Collection mới (`docs__qwen3-embedding-0.6b`) được tạo và nạp toàn bộ; collection cũ vẫn giữ trên Qdrant, xoá ở dashboard khi không cần (mục 13.5) |
| Đổi `CHUNK_TOKENIZER` | Như dòng trên nhưng dùng `chatbot ingest --rebuild` | |
| Nạp lại sạch từ đầu | `chatbot ingest --rebuild` | **Xoá cả collection** trên Qdrant rồi nạp lại: trong lúc nạp, máy hỏi đáp gần như không tìm thấy gì. Chỉ làm ngoài giờ |

`--force` nạp lại từng tệp và ghi đè: máy hỏi đáp vẫn dùng được trong lúc chạy. `--rebuild` thì không. Vì vậy ưu tiên `--force`.

---

## 10. Nạp tự động hằng đêm

Trên máy nạp, **Task Scheduler** → **Create Task...**:

| Thẻ | Đặt |
| --- | --- |
| General | Tên `Chatbot ingest`; **Run whether user is logged on or not** |
| Triggers | **Daily**, ví dụ 01:00 (ngoài giờ làm việc, Strata ít dùng) |
| Actions – Program/script | `cmd.exe` |
| Actions – Add arguments | `/c set PYTHONIOENCODING=utf-8& .venv\Scripts\chatbot.exe ingest >> logs\task-ingest.log 2>&1` |
| Actions – Start in | `D:\8. Project\AI_chatbot` (không đặt trong ngoặc kép) |
| Conditions | Bỏ tích "Start the task only if the computer is on AC power" (nếu là laptop thì nên giữ) |
| Settings | Tích "Run task as soon as possible after a scheduled start is missed" |

- `set PYTHONIOENCODING=utf-8&`: để chữ tiếng Việt ghi được vào tệp nhật ký (không có thì lỗi mã hoá). Viết liền `utf-8&`, không có dấu cách trước `&`.
- Nhật ký chính do chatbot tự ghi: `logs\<ngày>\ingest.log`, ví dụ `logs\2026-12-18\ingest.log` (HUONG_DAN.md mục 6.9). Mở tệp của ngày cần xem, tìm dòng `Xong trong` (tóm tắt) và các dòng `LỖI`.
- `>> logs\task-ingest.log 2>&1`: chỉ để giữ thông báo in ra TRƯỚC khi chatbot kịp mở tệp nhật ký (ví dụ `.env` ghi sai). Bình thường không cần mở tệp này.
- Chép tài liệu từ thư mục mạng tự động: tạo thêm một task chạy trước 30 phút (00:30), Program `robocopy`, Arguments là phần sau chữ `robocopy` ở mục 6.2 (giữ nguyên các dấu ngoặc kép).
- Tài khoản chạy task phải đọc được thư mục mạng (nếu dùng) và thư mục dự án.

Thử ngay: chuột phải task → **Run**, rồi mở `logs\<hôm nay>\ingest.log`.

---

## 11. Cấu hình máy hỏi đáp (bước 10)

Máy chạy `chatbot ui` / `chatbot api` (nên chính là máy nạp – khi đó bước 8 đã đủ, bỏ qua mục này).

Nếu là máy khác, `.env` của máy đó dùng **cùng** các giá trị: `EMBED_TARGET=remote`, `REMOTE_EMBED_MODEL`, `EMBED_API_KEY`, `QDRANT_URL`, `QDRANT_API_KEY`. Riêng `REMOTE_EMBED_URL` (nơi tạo vector **câu hỏi**) chọn một trong hai:

| Cách | `REMOTE_EMBED_URL` | Ưu / nhược |
| --- | --- | --- |
| Dùng server CPU trên Linux | `http://172.16.34.102:8001/v1` | Không cần thêm gì. Mỗi câu hỏi chờ thêm khoảng 1 giây; **trong lúc đang nạp hàng loạt** câu hỏi xếp hàng sau các lô nạp nên chậm hơn rõ rệt |
| Server embedding GPU trên máy 250 | `http://172.16.34.250:8001/v1` | Nhanh, không bị ảnh hưởng khi đang nạp. Máy 250 phải chạy **đúng tệp** `Qwen3-Embedding-4B-Q8_0.gguf` (HUONG_DAN.md mục 2, Bước 4, cách B) |

Rerank (`REMOTE_RERANK_URL`): máy hỏi đáp chạy rerank tại chỗ thì đặt `"CHAY_SERVER": "rerank"` trong `scripts\model_servers\config.py` để `start.py` chỉ chạy server rerank (mục 5, "Máy nạp có cần chạy server model không?"). Chọn cách "server embedding GPU trên máy 250" ở bảng trên thì máy 250 để `"ca_hai"`.

Kiểm tra: `chatbot check` trên máy hỏi đáp – `Embedding` cùng model và cùng số chiều với máy nạp; `Qdrant` cùng collection và số points khác 0. Sau đó mở lại `chatbot ui` / `api`.

---

## 12. Xem từng đoạn (chunk)

Mỗi điểm (point) trong Qdrant là **một đoạn**: một vector + "payload" gồm nội dung và thông tin nguồn.

| Trường payload | Nghĩa |
| --- | --- |
| `text` | Nội dung đoạn (đã gắn tên tệp, tiêu đề mục ở đầu) – đúng văn bản được nhúng và đưa cho Qwen4 |
| `file_name`, `file_path` | Tên tệp, đường dẫn tương đối trong `Documents/` |
| `chunk_index` | Số thứ tự đoạn trong tệp (0, 1, 2...) |
| `pages` / `sheet`, `rows` | Trang (PDF/DOCX) hoặc sheet và khoảng dòng (Excel); `location` là dạng dễ đọc |
| `section_path` | Đường dẫn tiêu đề mục, ví dụ `Quy trình > Bước 3` |
| `department`, `folder`, `file_type` | Phòng ban (thư mục cấp 1), thư mục, loại tệp |
| `doc_id`, `chunk_id` | Mã tệp, mã đoạn `<doc_id>#<chunk_index>` |
| `ocr`, `lang`, `file_mtime`, `file_hash` | Có qua OCR không, ngôn ngữ, ngày sửa tệp, mã băm tệp |

### 12.1. `chatbot chunks` (khuyên dùng)

Chạy trên máy Windows có `.env` trỏ tới Qdrant server và có `Documents\`. Đoạn xếp đúng thứ tự, kèm số token và cảnh báo (quá dài, rất ngắn, nghi rác OCR, trùng nội dung):

```powershell
PS> chatbot chunks "AVPE-0008"            # các đoạn của tệp có tên chứa "AVPE-0008"
PS> chatbot chunks "AVPE-0008" --full     # in toàn văn từng đoạn
PS> chatbot chunks ""                     # thống kê mọi tệp
PS> chatbot chunks --export               # chép đoạn của mọi tệp từ Qdrant ra data\chunks\*.json
```

Máy nạp đọc sẵn từ `data\chunks\<tệp>.json` (lưu lúc nạp); máy khác đọc thẳng từ Qdrant. Báo cáo Markdown đầy đủ lưu ở `data\debug\chunks_<tệp>.md`. Cách đọc kết quả và chỉnh chia đoạn: HUONG_DAN.md mục 7.2.

### 12.2. Giao diện chatbot

`DEV_MODE=true` → `chatbot ui` → tab **Dev › Chia đoạn**.

### 12.3. Dashboard Qdrant (xem thẳng dữ liệu trong Docker)

1. Mở `http://172.16.34.102:6333/dashboard`, nhập `QDRANT_API_KEY` khi được hỏi.
2. **Collections** → bấm `docs__qwen3-embedding-4b`.
3. Tab **Points**: mỗi thẻ là một đoạn với toàn bộ payload. Thứ tự thẻ theo mã điểm, không theo `chunk_index`.
4. Tab **Console**: gõ lệnh REST để lọc. Các đoạn của tệp có tên chứa "AVPE-0008":
   ```
   POST collections/docs__qwen3-embedding-4b/points/scroll
   {
     "filter": { "must": [ { "key": "file_name", "match": { "text": "AVPE-0008" } } ] },
     "limit": 100,
     "with_payload": ["chunk_index", "location", "section_path", "text"],
     "with_vector": false
   }
   ```
   Đếm số đoạn của tệp:
   ```
   POST collections/docs__qwen3-embedding-4b/points/count
   { "filter": { "must": [ { "key": "file_name", "match": { "text": "AVPE-0008" } } ] }, "exact": true }
   ```
   Số đoạn theo phòng ban:
   ```
   POST collections/docs__qwen3-embedding-4b/facet
   { "key": "department" }
   ```
   Các đoạn đến từ OCR (để soát lỗi chữ):
   ```
   POST collections/docs__qwen3-embedding-4b/points/scroll
   { "filter": { "must": [ { "key": "ocr", "match": { "value": true } } ] }, "limit": 20, "with_vector": false }
   ```
   `"match": {"text": ...}` tìm chuỗi con (phân biệt hoa thường); `"match": {"value": ...}` so khớp đúng giá trị.
5. Tab **Visualize**: vẽ các đoạn thành chấm theo độ gần nghĩa – đoạn cùng chủ đề nằm gần nhau, giúp thấy nhóm tài liệu hoặc đoạn "lạc loài".

### 12.4. Từ PowerShell, lưu ra tệp

```powershell
$h = @{ "api-key" = "<QDRANT_API_KEY>" }
$body = @{ filter = @{ must = @(@{ key = "file_name"; match = @{ text = "AVPE-0008" } }) }
           limit = 100; with_payload = $true; with_vector = $false } | ConvertTo-Json -Depth 6
$r = Invoke-RestMethod -Method Post -Headers $h -ContentType "application/json; charset=utf-8" `
       -Uri "http://172.16.34.102:6333/collections/docs__qwen3-embedding-4b/points/scroll" `
       -Body ([Text.Encoding]::UTF8.GetBytes($body))
$r.result.points | Sort-Object { $_.payload.chunk_index } |
  ForEach-Object { "#$($_.payload.chunk_index) $($_.payload.location)`n$($_.payload.text)`n" } |
  Out-File -Encoding utf8 chunks_AVPE-0008.txt
```

Muốn xem **đoạn nào được tìm thấy cho một câu hỏi**: `chatbot search "câu hỏi" --all` (HUONG_DAN.md mục 7.3).

---

## 13. Vận hành máy Linux

Mọi lệnh chạy trong `~/chatbot-embed`.

### 13.1. Lệnh thường dùng

| Việc | Lệnh |
| --- | --- |
| Trạng thái | `docker compose ps` |
| Nhật ký (theo dõi liên tục) | `docker compose logs -f embed` / `docker compose logs -f qdrant` (Ctrl+C để thoát) |
| CPU / RAM đang dùng | `docker stats --no-stream chatbot-embed chatbot-qdrant` |
| Dừng (giữ dữ liệu) | `docker compose stop` |
| Chạy lại sau khi dừng | `docker compose start` |
| Áp dụng thay đổi `.env` / `docker-compose.yml` | `docker compose up -d` (chỉ tạo lại container có thay đổi). **`start`/`restart` không áp dụng thay đổi** |
| Chuyển embedding CPU ↔ GPU | `docker compose stop embed` → `docker compose rm -f embed` → sửa `COMPOSE_FILE` trong `.env` → `docker compose up -d embed` (mục 3, "Dừng bản đang chạy và chuyển CPU ↔ GPU") |
| Bản embedding đang chạy | `docker inspect -f '{{.Config.Image}}' chatbot-embed` (`:server` = CPU, `:server-cuda` = GPU) |
| Khởi động lại embedding | `docker compose restart embed` |

### 13.2. Khởi động lại máy Linux

Không cần làm gì: Docker tự chạy lại hai container (`restart: unless-stopped` + `systemctl enable docker`). Kiểm tra bằng `docker compose ps`. Nếu trước đó bạn đã `docker compose stop` thì phải `docker compose start`.

### 13.3. Cập nhật phiên bản

```bash
$ docker compose pull          # tải image mới của llama.cpp và Qdrant
$ docker compose up -d         # chạy bằng image mới; dữ liệu Qdrant giữ nguyên
$ docker image prune -f        # xoá image cũ không dùng nữa (giải phóng đĩa)
```

Sau khi cập nhật: chạy lại mục 4.4 và `chatbot check`. Bản llama.cpp mới có thể cho vector lệch rất nhỏ so với bản cũ – không ảnh hưởng tìm kiếm, không cần nạp lại.

### 13.4. Sao lưu và khôi phục

Một bản sao lưu đầy đủ gồm **hai phần chụp cùng thời điểm** (không chạy `ingest` giữa hai lần chụp):

1. **Qdrant (Linux):** Dashboard → collection → tab **Snapshots** → **Take snapshot** → tải tệp về. Tệp cũng nằm trong `~/chatbot-embed/qdrant_snapshots/`. Hoặc `docker compose stop qdrant`, nén thư mục `qdrant_storage/`, rồi `docker compose start qdrant`.
2. **Máy nạp (Windows):** `data\registry.sqlite` và thư mục `data\chunks\`.

Khôi phục: Dashboard → **Snapshots** → **Upload snapshot** (hoặc chép lại `qdrant_storage/` khi Qdrant đang dừng); chép lại hai thứ trên máy nạp; chạy `chatbot ingest` để cập nhật các thay đổi sau thời điểm sao lưu.

Mất cả hai phần cũng không sao: `chatbot ingest --rebuild` dựng lại toàn bộ từ `Documents\`, chỉ tốn thời gian.

### 13.5. Dọn dẹp

| Việc | Cách |
| --- | --- |
| Xoá collection không dùng (ví dụ của model cũ) | Dashboard → Collections → menu ⋮ của collection → **Delete** |
| Xoá tệp model không dùng | `rm models/<tệp>.gguf` |
| Gỡ hẳn hai container (giữ thư mục dữ liệu) | `docker compose down` |
| Xoá toàn bộ, kể cả vector | `docker compose down` rồi `rm -rf ~/chatbot-embed` |

Đĩa máy Linux đã dùng 88%: theo dõi bằng `df -h ~` và `du -sh ~/chatbot-embed/*`.

### 13.6. Quay lại cách cũ (không dùng máy Linux)

`.env` của chatbot: để trống `QDRANT_URL`, đặt `EMBED_TARGET=local` → quay về server embedding trên máy chạy chatbot và thư mục `data\qdrant` (dữ liệu cũ vẫn còn, nhưng chưa có các tài liệu nạp sau khi chuyển; chạy `chatbot ingest` để bổ sung).

---

## 14. Xử lý lỗi

| Triệu chứng | Nguyên nhân | Cách sửa |
| --- | --- | --- |
| `docker compose up` báo `permission denied ... docker.sock` | Tài khoản chưa thuộc nhóm `docker` | `sudo usermod -aG docker $USER`, đăng xuất / đăng nhập lại |
| `required variable ... is missing a value` | Thiếu giá trị trong `~/chatbot-embed/.env` | Điền (bước 4); chạy lại `docker compose config --quiet` |
| `range of CPUs is from 0.01 to 24.00` | `EMBED_CPUS` lớn hơn số luồng máy | Giảm `EMBED_CPUS` (≤ `nproc`) |
| `Bind for 0.0.0.0:8001 failed: port is already allocated` | Cổng đã bị chương trình khác dùng | Đổi cổng bên trái trong `ports:` (mục 3, bước 1) |
| `chatbot-embed` restart liên tục; log `failed to load model` | Sai tên tệp model / tệp tải dở | Kiểm tra `EMBED_MODEL_FILE`, `ls -lh models/`, tải tiếp bằng `wget -c` |
| `chatbot check` Embedding / Qdrant: `Connection error`, `timed out` | Linux tắt, container dừng, tường lửa | `docker compose ps` trên Linux; `Test-NetConnection` (bước 7) |
| Embedding `401` | `EMBED_API_KEY` hai bên khác nhau, hoặc `.env` Linux có CRLF | So hai khoá; `grep -c $'\r' .env` phải ra 0 |
| Qdrant `401 Unauthorized` / `Must provide an API key` | `QDRANT_API_KEY` khác nhau hoặc để trống ở Windows | Điền giống nhau |
| Hỏi bị lỗi `Collection 'docs__...' doesn't exist` (404) / `CollectionMissingError` (503); `chatbot check` báo `Qdrant ... chưa có collection` | Máy hỏi đáp tìm một collection mà Qdrant không có. Tên collection = `docs__` + tên model embedding trong `.env`. Hay gặp: (1) máy nạp và máy hỏi ghi tên model khác nhau (ví dụ một máy `Qwen3-Embedding-0.6B`, máy kia `Qwen3-Embedding-4B`); (2) khác `QDRANT_URL` (sai IP, hoặc máy nạp để trống → đã nạp vào `data\qdrant` của chính nó); (3) chưa chạy `chatbot ingest` vào Qdrant này | Đọc dòng `Collection đang có:` trong thông báo lỗi. Có collection của model khác → sửa `REMOTE_EMBED_MODEL` máy hỏi **giống** máy nạp (và giống model thật trên Linux, xem `dim` trong `chatbot check`). Trống → chạy `chatbot ingest` trên máy nạp (mục 7) với `QDRANT_URL` trỏ Linux. Sau khi sửa `.env` thì khởi động lại `chatbot api` |
| `Collection ... có vector X chiều nhưng model ... cho Y chiều` | `REMOTE_EMBED_MODEL` ghi khác model đang chạy trên Linux | Sửa `REMOTE_EMBED_MODEL` đúng model (mục 5, bước 9) |
| Nạp báo `input is too large to process` | Một đoạn dài hơn `EMBED_CONTEXT` | Linux: `EMBED_CONTEXT=8192` → `docker compose up -d`; hoặc giảm `CHUNK_MAX_TOKENS` / `EXCEL_MAX_CHARS` |
| Nạp báo `ReadTimeout` | Lô 16 đoạn mất hơn 300 giây (CPU quá chậm / quá ít luồng) | Tăng `EMBED_THREADS`/`EMBED_CPUS`; hoặc dùng model 0.6B |
| Nạp chậm hơn ước tính nhiều | Phần lớn thời gian là OCR trên máy nạp, không phải embedding | Xem log: tệp PDF scan chiếm lâu; dùng bản gốc thay bản scan |
| Qwen4 trả lời chậm khi đang nạp | Embedding chiếm nhiều CPU | Giảm `EMBED_THREADS`/`EMBED_CPUS`; nạp ban đêm (mục 10) |
| Hỏi đáp chậm khi đang nạp | Máy hỏi đáp dùng chung server embedding CPU | Dùng server embedding GPU trên 250 cho câu hỏi (mục 11) |
| Chạy `ingest` ở máy khác bị nhúng lại toàn bộ | Máy đó không có sổ ghi | Chỉ nạp từ một máy (mục 8.1) |
| Tệp đã xoá vẫn được trích dẫn | Chạy `ingest --match` (không xét tệp đã xoá) hoặc nạp từ máy khác | Chạy `chatbot ingest` đầy đủ trên máy nạp |
| Bấm tên tệp nguồn không mở được | Máy hỏi đáp thiếu tệp trong `Documents\` | Đồng bộ `Documents\` (mục 6.3) |
| `logs\task-ingest.log` báo `UnicodeEncodeError` | Thiếu `set PYTHONIOENCODING=utf-8&` trong task | Sửa Arguments của task (mục 10) |
| Đĩa Linux đầy | Image cũ, snapshot, model thừa | `docker image prune -f`; xoá snapshot cũ trong `qdrant_snapshots/`; mục 13.5 |
| GPU: `could not select device driver "nvidia" with capabilities: [[gpu]]` | Chưa cài NVIDIA Container Toolkit | Mục 3, "(Tuỳ chọn) Chạy embedding bằng GPU", bước G2 |
| GPU: `unknown device` / `device ... not found` | `EMBED_GPU_ID` không có trên máy | Xem `nvidia-smi --query-gpu=index,name --format=csv`, sửa `EMBED_GPU_ID` |
| GPU: log `CUDA error: out of memory` / `failed to allocate`, container restart liên tục | Card không đủ VRAM | Chọn card trống khác, hoặc giảm `EMBED_GPU_LAYERS` (ví dụ 20), hoặc quay lại CPU |
| GPU: log `CUDA driver version is insufficient` | Driver cũ hơn image CUDA | `EMBED_GPU_IMAGE=ghcr.io/ggml-org/llama.cpp:server-cuda` (CUDA 12), hoặc cập nhật driver |
| Đã bật GPU nhưng log không có `offloaded ... to GPU`, tốc độ như CPU | Dùng `docker compose start`/`restart` thay vì `up -d` (chạy lại container cũ); hoặc dòng `COMPOSE_FILE` còn `#`, viết sai, `.env` có CRLF | `docker compose up -d embed`; `docker compose config \| grep image` phải thấy `server-cuda`; `grep -c $'\r' .env` phải ra 0 |

---

## 15. Tham khảo cấu hình

### 15.1. `docker-compose.yml`

| Phần | Ý nghĩa |
| --- | --- |
| `image: ghcr.io/ggml-org/llama.cpp:server` | Bản llama-server **chỉ CPU** (tự chọn tập lệnh nhanh nhất của CPU). Bản GPU nằm ở `docker-compose.gpu.yml` (dòng cuối bảng) |
| `ports: "8001:8080"` | Cổng 8001 của máy Linux → cổng 8080 trong container |
| `volumes: ./models:/models:ro` | Thư mục model, chỉ đọc |
| `cpus: ${EMBED_CPUS}` | Giới hạn số nhân container được dùng |
| `--embedding --pooling last` | Chế độ embedding đúng cho Qwen3-Embedding (giống server trên Windows) |
| `-c / -b / -ub ${EMBED_CONTEXT}` | Ngữ cảnh và kích thước lô; `-ub` ≥ độ dài một đoạn |
| `-t / -tb ${EMBED_THREADS}` | Số luồng sinh / xử lý lô (embedding dùng `-tb`) |
| `-ngl 0` | Không đưa lớp nào lên GPU |
| `docker-compose.gpu.yml` (tuỳ chọn) | Ghi đè dịch vụ `embed`: `image: ${EMBED_GPU_IMAGE}` (bản CUDA), `deploy.resources.reservations.devices` cấp card `${EMBED_GPU_ID}` (driver `nvidia`), `-ngl ${EMBED_GPU_LAYERS}`. Bật bằng `COMPOSE_FILE` trong `.env` |
| `--api-key` | Bắt buộc khoá khi gọi `/v1/...` (riêng `/health` không cần) |
| `qdrant/qdrant:latest` | Qdrant server |
| `QDRANT__SERVICE__API_KEY` | Bắt buộc header `api-key` cho mọi yêu cầu |
| `./qdrant_storage`, `./qdrant_snapshots` | Dữ liệu và bản chụp nằm ngay trong `~/chatbot-embed/`, dễ sao lưu |
| `restart: unless-stopped` | Tự chạy lại khi lỗi / khởi động máy |

### 15.2. `~/chatbot-embed/.env` (Linux)

| Biến | Mặc định | Ghi chú |
| --- | --- | --- |
| `EMBED_API_KEY` | (bắt buộc) | = `EMBED_API_KEY` của chatbot |
| `EMBED_MODEL_FILE` | `Qwen3-Embedding-4B-Q8_0.gguf` | Tệp trong `models/` |
| `EMBED_THREADS` | `8` | Số nhân thật trừ 2 |
| `EMBED_CPUS` | `8` | = `EMBED_THREADS`, ≤ `nproc` |
| `EMBED_CONTEXT` | `4096` | Tăng 8192 nếu có đoạn quá dài |
| `QDRANT_API_KEY` | (bắt buộc) | = `QDRANT_API_KEY` của chatbot |
| `COMPOSE_FILE` | (không có = CPU) | `docker-compose.yml:docker-compose.gpu.yml` = bật bản GPU |
| `EMBED_GPU_ID` | `0` | Chỉ bản GPU: card dùng cho embedding (`index` hoặc UUID) |
| `EMBED_GPU_LAYERS` | `99` | Chỉ bản GPU: số lớp đặt trên GPU |
| `EMBED_GPU_IMAGE` | `ghcr.io/ggml-org/llama.cpp:server-cuda` | Chỉ bản GPU: `server-cuda` (driver ≥ 525) hoặc `server-cuda13` (driver ≥ 580) |

### 15.3. `.env` của chatbot (Windows) – các biến liên quan

| Biến | Giá trị khi dùng máy Linux |
| --- | --- |
| `EMBED_TARGET` | `remote` |
| `REMOTE_EMBED_URL` | `http://172.16.34.102:8001/v1` (máy hỏi đáp có thể dùng server GPU trên 250 – mục 11) |
| `REMOTE_EMBED_MODEL` | `Qwen3-Embedding-4B` (khớp `EMBED_MODEL_FILE`) |
| `REMOTE_RERANK_URL`, `REMOTE_RERANK_MODEL` | Server rerank trên máy có GPU |
| `EMBED_API_KEY` | Giống Linux và server rerank |
| `QDRANT_URL` | `http://172.16.34.102:6333` |
| `QDRANT_API_KEY` | Giống Linux |
| `DOCS_DIR` | Thư mục tài liệu (mặc định `Documents`) |
