from __future__ import annotations

"""
===============================================================================
DATABASE.PY
===============================================================================
Tạo SQLAlchemy AsyncEngine + session factory cho SQL Server.

Nguyên tắc production:
- Engine được tạo một lần trong FastAPI lifespan.
- session_factory được dùng chung.
- Mỗi thao tác DB tạo AsyncSession RIÊNG.
- Không lưu một AsyncSession vào singleton service rồi cho nhiều request dùng chung.
"""

from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)


class Database:
    """
    Quản lý connection pool của SQL Server cho phần lưu hội thoại.

    Lưu ý:
    SafeSqlServerService của RAG có thể vẫn dùng pool riêng cho các predefined query.
    Nếu sau này bạn muốn tối ưu hơn, có thể gom lại thành một DB infrastructure chung.
    """

    def __init__(self, settings) -> None:
        # ------------------------------------------------------------------
        # LẤY CẤU HÌNH
        # ------------------------------------------------------------------
        # Các tên field dưới đây là tên khuyến nghị.
        host = "localhost"
        port = int(getattr(settings, "sql_server_port", 1433))
        database = "Test"
        username = "sa"
        password = "123456"
        driver = getattr(settings, "sql_server_odbc_driver", "ODBC Driver 17 for SQL Server")
        encrypt = str(getattr(settings, "sql_server_encrypt", "yes"))
        trust_server_certificate = str(getattr(settings, "sql_server_trust_server_certificate", "yes"))

        # ------------------------------------------------------------------
        # XÂY URL CHO mssql+aioodbc
        # ------------------------------------------------------------------
        database_url = URL.create(
            drivername="mssql+aioodbc",
            username=username,
            password=password,
            host=host,
            port=port,
            database=database,
            query={
                # Với SQLAlchemy SQL Server URL, key driver dùng chữ thường.
                "driver": driver,
                "Encrypt": encrypt,
                "TrustServerCertificate": trust_server_certificate,
            },
        )

        # ------------------------------------------------------------------
        # TẠO ASYNC ENGINE
        # ------------------------------------------------------------------
        # pool_pre_ping=True giúp kiểm tra connection trước khi phát cho request,
        # hữu ích khi SQL Server đóng connection idle hoặc mạng chập chờn.
        self.engine: AsyncEngine = create_async_engine(
            database_url,
            pool_pre_ping=True,
            pool_size=int(getattr(settings, "chat_db_pool_size", 10)),
            max_overflow=int(getattr(settings, "chat_db_max_overflow", 20)),
            pool_timeout=float(getattr(settings, "chat_db_pool_timeout_seconds", 10.0)),
            echo=bool(getattr(settings, "sqlalchemy_echo", False)),
        )

        # ------------------------------------------------------------------
        # TẠO SESSION FACTORY
        # ------------------------------------------------------------------
        # Mỗi lần gọi self.session_factory() sẽ tạo AsyncSession MỚI.
        self.session_factory: async_sessionmaker[AsyncSession] = async_sessionmaker(
            bind=self.engine,
            class_=AsyncSession,
            expire_on_commit=False,
            autoflush=False,
        )

    async def healthcheck(self) -> None:
        """
        Fail-fast lúc startup nếu DB chat không kết nối được.
        """
        from sqlalchemy import text

        async with self.session_factory() as session:
            await session.execute(text("SELECT 1"))

    async def close(self) -> None:
        """
        Đóng toàn bộ connection pool khi FastAPI shutdown.
        """
        await self.engine.dispose()