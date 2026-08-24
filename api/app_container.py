from __future__ import annotations

"""
===============================================================================
APP CONTAINER / BOOTSTRAP
===============================================================================
Dựng toàn bộ dependency đúng MỘT lần cho mỗi FastAPI process.  
Thay vì phải khởi tạo nó như sau:  
```python
    ollama = OllamaClient(settings)
    qdrant = QdrantRepository(settings)
    reranker = CrossEncoderDocumentReranker(...)
    service = QuestionAnsweringService(...)
    return await service.answer_question(...)
```
"""

import inspect
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, TypeVar

from app.clients.ollama_client import OllamaClient
from app.clients.qdrant_repository import QdrantRepository
from app.config import Settings, get_settings
from database.database import Database
from app.generation.answer_generator import RagAnswerGenerator
from app.generation.context_builder import AnswerContextBuilder
from app.retrieval.reranker import CrossEncoderDocumentReranker
from app.retrieval.retriever import DenseDocumentRetriever
from app.sql.intent_router import QuestionIntentRouter
from app.sql.query_registry import PredefinedSqlQueryRegistry
from app.sql.sql_service import SafeSqlServerService

from conversation.context_resolver import QuestionContextResolver
from conversation.repository import ConversationRepository
from conversation.service import ChatService
from conversation.summarizer import ConversationSummarizer
from app.services.question_answering_service import QuestionAnsweringService

logger = logging.getLogger(__name__)
T = TypeVar("T")


@dataclass(slots=True)
class AppContainer:
    """
    Danh sách các tài nguyên có thẻ tái sử dụng cho hội thoại  
    `Slot = True` ngăn chặn việc tự ý thêm các thuộc tính cho class này  
    ```python
    container.abc = 123  # Sẽ bị chặn
    ```
    `Resource` là danh sách các tài nguyên cần đóng trước khi shutdown hệ thống
    """
    settings: Settings
    database: Database
    chat_service: ChatService
    resources: list[Any]


async def _close_if_supported(resource: Any) -> None:
    """
    Đóng resource có phương thức aclose() hoặc close().
    """
    if resource is None:
        return

    for method_name in ("aclose", "close"):
        # Tìm kiếm xem resource này có phương thức đóng nào có tên như trên không
        method = getattr(resource, method_name, None)
        if not callable(method):
            continue

        # Tiến hành đóng
        result = method()
        # Nếu hàm đóng này là hàm bất đồng bộ thì sử dụng await
        if inspect.isawaitable(result):
            await result

        return


async def close_resources(resources: list[Any]) -> None:
    """
    Đóng theo thứ tự ngược với lúc tạo (reversed).  
    Vì có thể resource B phụ thuộc Resource A, nên cần đóng B trước khi đóng A
    """
    for resource in reversed(resources):
        try:
            await _close_if_supported(resource)
        except Exception:
            logger.exception("Không đóng được resource %s", type(resource).__name__)


def _construct_component(component_class: type[T], dependencies: Mapping[str, Any]) -> T:
    """
    Dựng component dựa trên tên parameter của constructor.  
    Contruct này nhận vào component_Class và trả về kiêu giống với component_class. Ví dụ:  
    ```python
    retriever = _construct_component(
        DenseDocumentRetriever,
        dependencies,
    )
    ```
    Thì `retriever` có kiểu là `DenseDocumentRetriever`
    """
    # Lấy các tham số cần truyền cho hàm đó.
    # Ví dụ: 
    # class Test:
    #   def __init__(
    #       self,
    #       settings,
    #       ollama_client,
    #       timeout=30,
    #   ):
    #     ...
    # Thì signature = settings, ollama_client, timeout
    signature = inspect.signature(component_class)
    # Khai báo kwargs sẽ là các tham số mà hàm yêu cầu, missing là các tham số mà hàm yêu cầu, nhưng đang bị thiếu, chưa có
    kwargs: dict[str, Any] = {}
    missing: list[str] = []

    for name, parameter in signature.parameters.items():
        # Bỏ qua cac tham số được khai báo *kwargs, *args
        if parameter.kind in {inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD}:
            continue

        # Nếu depencies tồn tại thì đưa nó vào kwarg
        if name in dependencies:
            kwargs[name] = dependencies[name]
        # còn không có trong danh sách, và tham số này không có giá trị mặc định thì thêm vào danh sách missing
        # Ví dụ hàm có tham số: top_k = 20,  đây có giá trị mặc định là 20 rồi nên không thêm vào missing
        elif parameter.default is inspect.Parameter.empty:
            missing.append(name)

    if missing:
        raise RuntimeError(f"Không dựng được {component_class.__name__}; thiếu dependency: " + ", ".join(missing))

    # Khởi tạo class này với các tham số đã có
    return component_class(**kwargs)


async def build_app_container() -> AppContainer:
    """
    Dựng application graph và fail-fast nếu dependency quan trọng lỗi.
    """
    # Đọc toàn bộ cấu hình ứng dụng
    settings = get_settings()
    resources: list[Any] = []

    try:
        # ------------------------------------------------------------------
        # 1. DATABASE
        # ------------------------------------------------------------------
        database = Database(settings)
        resources.append(database)
        # Fail-fast: API không nên startup nếu bảng chat DB hoàn toàn không kết nối được.
        await database.healthcheck()

        # ------------------------------------------------------------------
        # 2. OLLAMA CLIENT
        # ------------------------------------------------------------------
        ollama_client = OllamaClient(settings)
        resources.append(ollama_client)

        # ------------------------------------------------------------------
        # 3. QDRANT
        # ------------------------------------------------------------------
        qdrant_repository = QdrantRepository(settings)
        resources.append(qdrant_repository)
        await qdrant_repository.ensure_collection()

        # ------------------------------------------------------------------
        # 4. SQL QUERY REGISTRY + SAFE SQL SERVICE
        # ------------------------------------------------------------------
        # Lấy danh sách các câu truy vấn đã được khai báo, và tạo SQL Server để gọi truy vấn
        query_registry = PredefinedSqlQueryRegistry()
        sql_server_service = SafeSqlServerService(settings=settings, query_registry=query_registry)
        resources.append(sql_server_service)
        # Khởi chạy SQL trước để fast-fail (Đây là Server truy vấn dữ liệu nghiệp vụ)
        if (sql_server_service.is_enabled() and bool(getattr(settings, "sql_server_warmup_on_startup", False))):
            await sql_server_service.startup()

        # ------------------------------------------------------------------
        # 5. BUILD EXISTING RAG COMPONENTS
        # ------------------------------------------------------------------
        # Các phụ thuộc được thêm vào sau khi khai báo ở những hàm bên dưới
        dependencies: dict[str, Any] = {
            "settings": settings,
            "ollama_client": ollama_client,
            "qdrant_repository": qdrant_repository,
            "query_registry": query_registry,
            "sql_server_service": sql_server_service,
        }
        
        # Retriever để truy xuất các tài liệu phù hợp với câu hỏi của người dùng
        retriever = _construct_component(DenseDocumentRetriever, dependencies)
        dependencies["retriever"] = retriever
        # Rerank là chọn ra top k những đoạn tốt nhất sau khi retriever thực hiện
        reranker = _construct_component(CrossEncoderDocumentReranker, dependencies)
        dependencies["reranker"] = reranker

        # Tạo intent_router để lựa chọn chế độ trả lời câu hỏi gnuwoif dùng
        intent_router = QuestionIntentRouter(
            ollama_client=ollama_client,
            query_registry=query_registry,
            sql_server_service=sql_server_service,
            settings=settings,
        )
        dependencies["intent_router"] = intent_router

        context_builder = _construct_component(AnswerContextBuilder, dependencies)
        dependencies["context_builder"] = context_builder

        answer_generator = _construct_component(RagAnswerGenerator, dependencies)

        question_answering_service = QuestionAnsweringService(
            settings=settings,
            retriever=retriever,
            reranker=reranker,
            intent_router=intent_router,
            sql_server_service=sql_server_service,
            context_builder=context_builder,
            answer_generator=answer_generator,
        )

        # ------------------------------------------------------------------
        # 6. CONVERSATION LAYER
        # ------------------------------------------------------------------
        conversation_repository = ConversationRepository(database.session_factory, stale_processing_seconds=int(getattr(settings, "chat_stale_processing_seconds", 360)))

        question_resolver = QuestionContextResolver(ollama_client, timeout_seconds=float(getattr(settings, "chat_resolver_timeout_seconds", 30.0)))

        summarizer = ConversationSummarizer(
            repository=conversation_repository,
            ollama_client=ollama_client,
            keep_recent_turns=int(getattr(settings, "chat_keep_recent_turns", 8)),
            trigger_unsummarized_turns=int(getattr(settings, "chat_summary_trigger_turns", 14)),
            timeout_seconds=float(getattr(settings, "chat_summary_timeout_seconds", 45.0)),
        )

        chat_service = ChatService(
            conversation_repository=conversation_repository,
            question_resolver=question_resolver,
            question_answering_service=question_answering_service,
            summarizer=summarizer,
            recent_message_limit=int(getattr(settings, "chat_recent_message_limit", 8)),
            recent_fact_limit=int(getattr(settings, "chat_recent_fact_limit", 4)),
        )

        return AppContainer(
            settings=settings,
            database=database,
            chat_service=chat_service,
            resources=resources,
        )

    except Exception:
        await close_resources(resources)
        raise