"""
Các field nên BỔ SUNG vào Settings hiện tại của bạn.

Đây không phải Settings thay thế toàn bộ config.py cũ; mục đích là cho bạn thấy
những cấu hình Conversation Layer cần có.

Nếu Settings của bạn dùng pydantic-settings, copy các field này vào class Settings.
"""

# SQL Server connection cho chat storage.
sql_server_host: str = "localhost"
sql_server_port: int = 1433
sql_server_database: str = "Test"
sql_server_username: str = "sa"
sql_server_password: str = "123456"
sql_server_odbc_driver: str = "ODBC Driver 17 for SQL Server"
sql_server_encrypt: str = "yes"
sql_server_trust_server_certificate: str = "yes"

# SQLAlchemy chat connection pool.
chat_db_pool_size: int = 10
chat_db_max_overflow: int = 20
chat_db_pool_timeout_seconds: float = 10.0
sqlalchemy_echo: bool = False

# Nếu turn processing quá thời gian này, request mới được phép cleanup turn cũ.
# Nên lớn hơn timeout tổng của QuestionAnsweringService.
chat_stale_processing_seconds: int = 360

# Context hội thoại gần.
chat_recent_message_limit: int = 8
chat_recent_fact_limit: int = 4

# Resolver "nó/đó/cái trên".
chat_resolver_timeout_seconds: float = 30.0

# Rolling summary.
chat_keep_recent_turns: int = 8
chat_summary_trigger_turns: int = 14
chat_summary_timeout_seconds: float = 45.0

# Router production.
router_timeout_seconds: float = 30.0
router_min_sql_confidence: float = 0.65
router_max_question_characters: int = 4000
router_max_query_key_characters: int = 200
router_max_parameter_count: int = 20
router_max_parameter_string_characters: int = 500
router_max_parameter_list_items: int = 100