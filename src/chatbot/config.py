"""
config.py – Đọc cấu hình từ tệp .env và gom vào MỘT đối tượng `settings`.

Mọi module khác chỉ cần:
    from chatbot.config import settings
    print(settings.llm_model)

Vì sao gom về một chỗ?
    - Đổi máy chạy embedding/rerank (local <-> 172.16.34.250), đổi Qdrant local
      <-> server... đều chỉ sửa .env, không phải sửa code.
    - pydantic-settings tự kiểm tra kiểu: ghi "RERANK_TOP_N=abc" sẽ báo lỗi ngay
      khi khởi động thay vì lỗi khó hiểu ở giữa chừng.

Thứ tự ưu tiên giá trị: biến môi trường của hệ điều hành > tệp .env > giá trị
mặc định viết trong class bên dưới.
"""

from __future__ import annotations

import re
from functools import cached_property
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# Thư mục gốc dự án = 3 cấp trên tệp này: src/chatbot/config.py -> AI_chatbot/
# Dùng để biến các đường dẫn tương đối trong .env (ví dụ "data/qdrant")
# thành đường dẫn tuyệt đối, dù bạn chạy lệnh từ thư mục nào.
PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Toàn bộ cấu hình. Tên trường viết thường = tên biến trong .env viết HOA."""

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",  # biến lạ trong .env thì bỏ qua, không báo lỗi
    )

    # ------------------------------------------------------------------ #
    # 1. Model trả lời (Qwen4 qua Strata)
    # ------------------------------------------------------------------ #
    llm_base_url: str = "http://172.16.34.102:8068/v1"
    llm_model: str = "qwen4-35b-a3b-balanced"
    # Chấp nhận cả tên LLM_API_KEY lẫn API_KEY (tên trong tệp .env ban đầu)
    llm_api_key: str = Field(default="", validation_alias=AliasChoices("LLM_API_KEY", "API_KEY"))
    llm_temperature: float = 0.7          # càng cao câu trả lời càng đa dạng/ngẫu nhiên
    llm_top_p: float = 0.8                # chỉ chọn trong nhóm token có tổng xác suất tới ngưỡng này
    llm_top_k: int = 20                   # chỉ chọn trong K token xác suất cao nhất
    llm_presence_penalty: float = 1.5     # phạt lặp lại chủ đề đã xuất hiện
    llm_max_tokens: int = 2048            # độ dài tối đa của một câu trả lời (token)
    llm_reasoning_effort: str = "off"     # mức "suy nghĩ" của model (off = tắt cho nhanh)

    # ------------------------------------------------------------------ #
    # 2. Embedding + Rerank: hai bộ cấu hình, chọn bằng EMBED_TARGET
    # ------------------------------------------------------------------ #
    # local  = server embedding/rerank chạy cùng máy chatbot (127.0.0.1)
    # remote = máy 172.16.34.250 (model 4B, chính xác hơn)
    embed_target: Literal["local", "remote"] = "local"

    # --- Bộ "local" (dùng khi EMBED_TARGET=local) ---
    local_embed_url: str = "http://127.0.0.1:8001/v1"
    local_embed_model: str = "Qwen3-Embedding-0.6B"
    local_rerank_url: str = "http://127.0.0.1:8002/v1"
    local_rerank_model: str = "Qwen3-Reranker-0.6B"

    # --- Bộ "remote" (dùng khi EMBED_TARGET=remote) ---
    remote_embed_url: str = "http://172.16.34.250:8001/v1"
    remote_embed_model: str = "Qwen3-Embedding-4B"
    remote_rerank_url: str = "http://172.16.34.250:8002/v1"
    remote_rerank_model: str = "Qwen3-Reranker-4B"

    embed_api_key: str = "local-key"   # khoá gọi server embedding/rerank (server nội bộ thường không kiểm tra)

    # ------------------------------------------------------------------ #
    # 3. Qdrant
    # ------------------------------------------------------------------ #
    qdrant_url: str = ""            # trống = chạy local, lưu tệp
    qdrant_path: Path = Path("data/qdrant")   # thư mục lưu khi chạy local (QDRANT_URL trống)
    qdrant_api_key: str = ""
    qdrant_collection_prefix: str = "docs"    # tiền tố tên collection; tên đầy đủ xem collection_name

    # ------------------------------------------------------------------ #
    # 4. Nạp tài liệu
    # ------------------------------------------------------------------ #
    docs_dir: Path = Path("Documents")            # thư mục chứa tài liệu cần nạp
    data_dir: Path = Path("data")                 # thư mục dữ liệu sinh ra (registry, bản chuyển đổi, trace...)
    chunk_tokenizer: str = "Qwen/Qwen3-Embedding-0.6B"   # tokenizer dùng đếm token khi chia đoạn
    chunk_max_tokens: int = 512       # số token tối đa một đoạn
    excel_rows_per_chunk: int = 20    # số dòng Excel gom vào một đoạn
    excel_max_chars: int = 2500       # độ dài tối đa một đoạn Excel (ký tự, ~600–800 token tiếng Việt)
    pdf_ocr: bool = True              # bật OCR cho PDF scan (chậm)
    pdf_ocr_engine: str = "easyocr"   # easyocr | rapidocr | auto
    ocr_langs: str = "vi,en"          # ngôn ngữ cho EasyOCR, cách nhau dấu phẩy
    # Thiết bị chạy model đọc bố cục/bảng + EasyOCR của Docling: cpu | cuda | auto.
    # cuda/auto chỉ có tác dụng khi đã cài torch BẢN GPU (docs/HUONG_DAN.md, mục 7.2)
    pdf_device: Literal["cpu", "cuda", "auto"] = "cpu"
    # Trần VRAM (GB) cho việc đọc PDF/OCR bằng GPU; 0 = không giới hạn. Đặt khi card còn chạy
    # server rerank/embedding, ví dụ card 12 GB + rerank 4B (~5 GB) -> 6 (xem convert._limit_gpu_memory)
    pdf_gpu_max_gb: float = 0
    # true = "chatbot ingest" đọc PDF/DOCX trong một tiến trình con (ingest/worker.py): thư viện C
    # (torch/OCR/đọc PDF) làm sập thì chỉ tệp đó bị ghi lỗi kèm mã thoát, các tệp sau vẫn nạp.
    # false = đọc ngay trong tiến trình chính (như trước; sập là cả lượt nạp dừng)
    ingest_subprocess: bool = True

    # --- Mã nguồn (xem ingest/code.py) ---
    # true = nạp cả tệp mã nguồn / văn bản thuần (.py, .cs, .sql, .md...) trong Documents
    code_enabled: bool = False
    # Đuôi tệp coi là mã nguồn (cách nhau dấu phẩy, viết thường, có dấu chấm)
    code_extensions: str = (".py,.cs,.vb,.sql,.js,.jsx,.ts,.tsx,.vue,.java,.kt,.go,.rs,.c,.h,.cpp,.hpp,"
                            ".php,.rb,.ps1,.bat,.cmd,.sh,.xaml,.xml,.config,.json,.yaml,.yml,.toml,.ini,"
                            ".md,.txt,.html,.css")
    # Thư mục bỏ qua (tên thư mục ở BẤT KỲ cấp nào): thư viện tải về, tệp build, git
    code_exclude_dirs: str = (".git,.svn,.vs,.vscode,.idea,.venv,venv,env,node_modules,bin,obj,packages,"
                              "__pycache__,dist,build,out,target,.pytest_cache,.mypy_cache,migrations_backup")
    # Tên tệp bỏ qua (mẫu kiểu *.min.js, không phân biệt hoa thường): tệp sinh tự động, khoá thư viện, bí mật
    code_exclude_files: str = ("*.min.js,*.min.css,*.map,*.designer.cs,*.g.cs,*.g.i.cs,assemblyinfo.cs,"
                               "package-lock.json,yarn.lock,pnpm-lock.yaml,poetry.lock,*.lock,"
                               "secrets.json,*secret*,.env*,id_rsa*")
    code_max_file_kb: int = 500       # tệp lớn hơn -> bỏ qua (thường là tệp sinh tự động / dữ liệu)
    code_max_chars: int = 2500        # độ dài tối đa một đoạn mã (ký tự, ~700 token)

    # ------------------------------------------------------------------ #
    # 5. Tìm kiếm và trả lời
    # ------------------------------------------------------------------ #
    retrieve_top_k: int = 40          # số đoạn ứng viên lấy từ Qdrant trước khi rerank
    rerank_enabled: bool = True       # false = bỏ rerank, dùng thứ hạng tìm kiếm gốc
    rerank_top_n: int = 6             # số đoạn tốt nhất giữ lại đưa cho model
    rerank_min_score: float = 0.3     # điểm rerank (0–1) thấp hơn ngưỡng này thì loại

    # ------------------------------------------------------------------ #
    # 6. API cho Open WebUI (chatbot api)
    # ------------------------------------------------------------------ #
    rag_api_key: str = ""           # trống = không cần khoá (chỉ nên dùng trong mạng nội bộ)

    # ------------------------------------------------------------------ #
    # 6b. Xác thực người dùng cho REST API /api/v1 (xem api/auth.py)
    # ------------------------------------------------------------------ #
    # api_key     : chương trình gọi (đã tin cậy) tự truyền user_id; bảo vệ bằng RAG_API_KEY.
    # app_session : người gọi gửi "Authorization: Bearer <token đăng nhập của app desktop>";
    #               API tự tra token trong CSDL của app (bảng AuthSessions) để biết là ai.
    #               user_id do client gửi lên bị BỎ QUA -> không ai giả danh được người khác.
    api_auth_mode: Literal["api_key", "app_session"] = "api_key"
    app_auth_server: str = ""                     # SQL Server của app desktop, ví dụ 172.16.33.123
    app_auth_db: str = ""                         # CSDL của app desktop, ví dụ LabelInspection
    app_auth_user: str = ""                       # login SQL dùng để tra token (trống = đăng nhập Windows)
    app_auth_password: str = ""
    # query     : SELECT thẳng AuthSessions + Users (cần quyền SELECT 2 bảng này)
    # procedure : EXEC procedure tra token (khuyên dùng: login chỉ cần quyền EXECUTE, xem
    #             scripts/sql/03_app_auth_login.sql và migration của app desktop)
    app_auth_method: Literal["query", "procedure"] = "query"
    app_auth_procedure: str = "dbo.usp_Chatbot_ResolveSession"
    app_auth_cache_seconds: int = 60              # nhớ kết quả tra token bấy nhiêu giây (đăng xuất có hiệu lực chậm tối đa chừng này)
    app_auth_owner_prefix: str = "app:"           # chủ cuộc trò chuyện lưu là "app:<UserId>" (tránh trùng user_id kiểu cũ)
    # CHỈ ĐỂ KIỂM THỬ: cho tài khoản có quyền trong CHAT_ADMIN_PRIVILEGES (theo cột Privilege của app)
    # XEM (chỉ đọc) MỌI cuộc trò chuyện của mọi người. Mặc định tắt; mỗi lần xem đều ghi log.
    chat_admin_view: bool = False
    chat_admin_privileges: str = "Admin"          # "Admin,SuperAdmin"

    # ------------------------------------------------------------------ #
    # 7. SQL Server (chatbot tự viết SELECT để tra dữ liệu)
    # ------------------------------------------------------------------ #
    sql_enabled: bool = False                     # bật tính năng tra SQL
    sql_server: str = r".\SQLEXPRESS"             # địa chỉ SQL Server chứa CSDL nghiệp vụ
    sql_databases: str = ""                       # "DB1,DB2"
    sql_driver: str = "ODBC Driver 18 for SQL Server"
    sql_auth: Literal["windows", "sql"] = "windows"   # windows: Windows + EXECUTE AS; sql: login+mật khẩu (xem sql/db.py)
    sql_user: str = "chatbot_reader"              # login chỉ-đọc
    sql_password: str = ""                        # dùng khi SQL_AUTH=sql
    sql_max_rows: int = 50                        # số dòng tối đa lấy về mỗi truy vấn
    sql_timeout: int = 20                         # giây; quá thì huỷ truy vấn
    sql_exclude_tables: str = ""                  # "dbo.Users,dbo.AuthSessions"
    sql_descriptions_file: Path = Path("config/db_descriptions.yaml")  # mô tả bảng/cột viết tay cho model
    sql_max_queries: int = 5                      # số câu SELECT tối đa model được chạy cho MỘT câu hỏi

    # ------------------------------------------------------------------ #
    # 8. Bộ nhớ hội thoại
    # ------------------------------------------------------------------ #
    memory_max_turns: int = 10            # số lượt hỏi–đáp GẦN NHẤT gửi nguyên văn cho model
    memory_max_answer_chars: int = 1500   # mỗi câu trả lời cũ cắt còn bấy nhiêu ký tự
    memory_rewrite: bool = True           # viết lại câu hỏi nối tiếp thành câu hỏi đầy đủ trước khi tìm

    # ------------------------------------------------------------------ #
    # 9. Agent và chế độ dev
    # ------------------------------------------------------------------ #
    agent_max_steps: int = 8              # số vòng tối đa model được gọi công cụ (SQL, tìm thêm) cho 1 câu hỏi
    dev_mode: bool = False                # true = tab Dev, hiện câu SQL, chi tiết rerank/trace
    trace_enabled: bool = True            # ghi chi tiết từng câu hỏi vào data/traces.sqlite (xem bằng "chatbot traces")

    # ------------------------------------------------------------------ #
    # 10. Lưu hội thoại vào SQL Server (hôm nay hỏi dở, mai hỏi tiếp)
    # ------------------------------------------------------------------ #
    chat_store_enabled: bool = False              # bật lưu hội thoại vào SQL Server
    chat_db_server: str = ""                      # trống = dùng SQL_SERVER
    chat_db_name: str = "Chatbot"                   # CSDL riêng để lưu hội thoại (tạo bằng scripts/sql/02_chat_db.sql)
    chat_db_user: str = "chatbot_app"               # login chỉ được SELECT/INSERT/UPDATE trong schema chat (KHÔNG có DELETE)
    chat_db_password: str = ""                    # dùng khi SQL_AUTH=sql
    chat_retention_days: int = 30                 # quá số ngày này -> cuộc trò chuyện bị VÔ HIỆU HOÁ (không xoá)
    chat_retention_from: Literal["created", "last_activity"] = "created"   # tính ngày từ lúc tạo hay lần nhắn cuối
    chat_summary_enabled: bool = True             # tóm tắt các lượt cũ hơn MEMORY_MAX_TURNS lượt gần nhất

    # ------------------------------------------------------------------ #
    # 11. Nguồn điện (chống máy ngủ giữa chừng – xem power.py)
    # ------------------------------------------------------------------ #
    # off = không can thiệp; busy = chỉ chặn ngủ khi đang xử lý câu hỏi; always = luôn chặn ngủ
    keep_awake: Literal["off", "busy", "always"] = "busy"

    # ------------------------------------------------------------------ #
    # 12. Nhật ký (logs\<ngày>\<lệnh>.log – xem logfiles.py)
    # ------------------------------------------------------------------ #
    log_keep_days: int = 30       # xoá thư mục log của ngày cũ hơn bấy nhiêu ngày; 0 = giữ mãi

    # ================================================================== #
    # Các giá trị SUY RA từ cấu hình ở trên (không đặt trực tiếp trong .env)
    # ================================================================== #

    @property
    def embed_url(self) -> str:
        """URL server embedding theo EMBED_TARGET đang chọn."""
        return self.local_embed_url if self.embed_target == "local" else self.remote_embed_url

    @property
    def embed_model(self) -> str:
        """Tên model embedding theo EMBED_TARGET."""
        return self.local_embed_model if self.embed_target == "local" else self.remote_embed_model

    @property
    def rerank_url(self) -> str:
        """URL server rerank theo EMBED_TARGET."""
        return self.local_rerank_url if self.embed_target == "local" else self.remote_rerank_url

    @property
    def rerank_model(self) -> str:
        """Tên model rerank theo EMBED_TARGET."""
        return self.local_rerank_model if self.embed_target == "local" else self.remote_rerank_model

    @property
    def collection_name(self) -> str:
        """
        Tên collection trong Qdrant, gắn với model embedding.

        Ví dụ: "docs__qwen3-embedding-0.6b".
        Lý do: vector của model 0.6B (1024 chiều) và 4B (2560 chiều) KHÔNG so
        sánh được với nhau. Đổi model thì phải có collection mới và nạp lại.
        Nếu hai máy chạy CÙNG một model thì dùng chung collection, đổi máy
        không cần nạp lại.
        """
        slug = re.sub(r"[^a-z0-9.\-]+", "-", self.embed_model.lower()).strip("-")
        return f"{self.qdrant_collection_prefix}__{slug}"

    # --- Đường dẫn tuyệt đối (đường dẫn tương đối tính từ thư mục dự án) ---
    @cached_property
    def docs_path(self) -> Path:
        """Thư mục tài liệu (đường dẫn tuyệt đối)."""
        return _abs(self.docs_dir)

    @cached_property
    def data_path(self) -> Path:
        """Thư mục dữ liệu sinh ra (tự tạo nếu chưa có)."""
        p = _abs(self.data_dir)
        p.mkdir(parents=True, exist_ok=True)
        return p

    @cached_property
    def qdrant_local_path(self) -> Path:
        """Thư mục Qdrant local (đường dẫn tuyệt đối)."""
        return _abs(self.qdrant_path)

    @property
    def converted_path(self) -> Path:
        """Nơi lưu bản Markdown của từng tệp sau khi chuyển đổi (để kiểm tra bằng mắt)."""
        p = self.data_path / "converted"
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def registry_path(self) -> Path:
        """Tệp SQLite ghi lại tệp nào đã nạp, mã băm bao nhiêu (để biết tệp mới/đổi/xoá)."""
        return self.data_path / "registry.sqlite"

    @property
    def code_extension_set(self) -> set[str]:
        """CODE_EXTENSIONS -> {".py", ".cs", ...}; rỗng nếu CODE_ENABLED=false."""
        if not self.code_enabled:
            return set()
        return {("." + x.strip().lower().lstrip(".")) for x in self.code_extensions.split(",") if x.strip()}

    @property
    def code_exclude_dir_set(self) -> set[str]:
        """CODE_EXCLUDE_DIRS -> {"node_modules", "bin", ...} (viết thường)."""
        return {x.strip().lower() for x in self.code_exclude_dirs.split(",") if x.strip()}

    @property
    def code_exclude_file_patterns(self) -> list[str]:
        """CODE_EXCLUDE_FILES -> ["*.min.js", ...] (viết thường, so bằng fnmatch)."""
        return [x.strip().lower() for x in self.code_exclude_files.split(",") if x.strip()]

    @property
    def sql_database_list(self) -> list[str]:
        """SQL_DATABASES tách thành danh sách tên CSDL."""
        return [x.strip() for x in self.sql_databases.split(",") if x.strip()]

    @property
    def sql_excluded(self) -> set[str]:
        """Tên bảng bị ẩn, dạng chữ thường "schema.bảng"."""
        return {x.strip().lower() for x in self.sql_exclude_tables.split(",") if x.strip()}

    @property
    def chunks_path(self) -> Path:
        """Nơi lưu danh sách đoạn (JSON) của từng tệp khi nạp – để xem lại cách chia đoạn."""
        p = self.data_path / "chunks"
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def traces_path(self) -> Path:
        """SQLite ghi lại chi tiết từng câu hỏi (câu viết lại, đoạn rerank, SQL...) cho dev xem."""
        return self.data_path / "traces.sqlite"

    def describe(self) -> str:
        """Tóm tắt cấu hình đang dùng (KHÔNG in khoá API) để in ra màn hình."""
        qdrant = self.qdrant_url or f"local: {self.qdrant_local_path}"
        return (
            f"LLM       : {self.llm_model} @ {self.llm_base_url}\n"
            f"Embedding : {self.embed_model} @ {self.embed_url}  (EMBED_TARGET={self.embed_target})\n"
            f"Rerank    : {self.rerank_model} @ {self.rerank_url}  (bật={self.rerank_enabled})\n"
            f"Qdrant    : {qdrant}  collection={self.collection_name}\n"
            f"Tài liệu  : {self.docs_path}  (đọc PDF/OCR bằng {self.pdf_device}, PDF_DEVICE; "
            f"mã nguồn: {'BẬT, ' + str(len(self.code_extension_set)) + ' loại tệp' if self.code_enabled else 'tắt'}, CODE_ENABLED)\n"
            f"SQL Server: {(self.sql_server + ' ' + str(self.sql_database_list) + ' auth=' + self.sql_auth) if self.sql_enabled else 'tắt'}\n"
            f"Bộ nhớ    : {self.memory_max_turns} lượt + tóm tắt={self.chat_summary_enabled}, viết lại câu hỏi="
            f"{self.memory_rewrite} · Dev mode={self.dev_mode}\n"
            f"Lưu hội thoại: " + (f"{self.chat_server}/{self.chat_db_name} (giữ {self.chat_retention_days} ngày "
                                  f"tính từ {self.chat_retention_from}, quá hạn -> vô hiệu hoá)"
                                  if self.chat_store_enabled else "tắt") + "\n"
            f"Agent     : tối đa {self.agent_max_steps} vòng công cụ, {self.sql_max_queries} câu SQL/câu hỏi · "
            f"giữ máy thức={self.keep_awake}\n"
            f"Xác thực REST: " + (f"token app desktop @ {self.app_auth_server}/{self.app_auth_db} "
                                  f"(cách tra={self.app_auth_method}, nhớ {self.app_auth_cache_seconds}s)"
                                  if self.api_auth_mode == "app_session"
                                  else "RAG_API_KEY + user_id do chương trình gọi truyền vào")
            + (f"\nADMIN XEM TOÀN BỘ: BẬT cho quyền {self.chat_admin_privileges} (chỉ để kiểm thử!)"
               if self.chat_admin_view else "")
        )

    @property
    def chat_server(self) -> str:
        """SQL Server lưu hội thoại: CHAT_DB_SERVER, trống thì dùng chung SQL_SERVER."""
        return self.chat_db_server or self.sql_server


def _abs(p: Path) -> Path:
    """Đường dẫn tương đối -> tính từ thư mục dự án; tuyệt đối thì giữ nguyên."""
    return p if p.is_absolute() else (PROJECT_ROOT / p).resolve()


# Đối tượng dùng chung cho cả chương trình. Tạo một lần khi import.
settings = Settings()
