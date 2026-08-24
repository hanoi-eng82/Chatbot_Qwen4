from __future__ import annotations
import logging
from contextlib import asynccontextmanager
import uvicorn

from fastapi import Depends, FastAPI, HTTPException, Request, status

# Mở comment 3 dòng bên dưới mỗi khi test (Chạy trực tiếp hàm if __main__)
import os,sys
PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.append(PROJECT_DIR)

from chat_schemas import  ChatRequest, CreateConversationRequest, CreateConversationResponse
from app_container import AppContainer, build_app_container, close_resources
from conversation.repository import ConversationBusyError, ConversationNotFoundError, DuplicateRequestInProgressError
from app.services.question_answering_service import QuestionPipelineStageTimeoutError, QuestionPipelineTimeoutError

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Khởi động các dịch vụ sẵn cho Chatbot  
    Đóng các dịch vụ trước khi tawtsmasy chủ
    """
    container = await build_app_container()
    app.state.container = container

    try:
        yield
    finally:
        await close_resources(container.resources)


app = FastAPI(
    title="Internal RAG Chat API",
    version="1.0.0",
    lifespan=lifespan,
)


def get_container(request: Request) -> AppContainer:
    """
    Lấy danh sách các trạng thái của tài nguyên đã được tải trước
    """
    container = getattr(request.app.state, "container", None)
    if container is None:
        raise RuntimeError("AppContainer chưa được khởi tạo.")
    return container


@app.get("/health")
async def health(container: AppContainer = Depends(get_container)) -> dict[str, str]:
    """
    Kiểm tra các dịch vụ có sẵn sàng hay không
    """
    await container.database.healthcheck()
    return {"status": "ok"}


@app.post("/api/v1/conversations", response_model=CreateConversationResponse, status_code=status.HTTP_201_CREATED)
async def create_conversation(body: CreateConversationRequest, container: AppContainer = Depends(get_container)) -> CreateConversationResponse:
    """
    Tạo một cửa sổ chat mới
    """
    chat_service = container.chat_service
    repository = chat_service.conversation_repository

    conversation_id = await repository.create_conversation(tenant_id=body.tenant_id, user_id=body.user_id, title=body.title)

    return CreateConversationResponse(conversation_id=conversation_id)


@app.post("/api/v1/chat")
async def chat(
    body: ChatRequest,
    container: AppContainer = Depends(get_container),
):
    """
    Endpoint chat multi-turn.

    Production authentication:
    - tenant_id/user_id nên lấy từ JWT/SSO.
    - Không nên tin hoàn toàn giá trị frontend gửi trong body.
    """

    try:
        return await container.chat_service.answer(body)

    except ConversationNotFoundError as exception:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation không tồn tại.",
        ) from exception

    except ConversationBusyError as exception:
        # Cùng conversation đang có câu hỏi khác chạy.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exception),
            headers={"Retry-After": "2"},
        ) from exception

    except DuplicateRequestInProgressError as exception:
        # Client retry quá sớm với cùng request_id.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exception),
            headers={"Retry-After": "2"},
        ) from exception

    except (QuestionPipelineTimeoutError, QuestionPipelineStageTimeoutError) as exception:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail="Quá trình xử lý câu hỏi vượt thời gian cho phép.",
        ) from exception

    except (TypeError, ValueError) as exception:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exception),
        ) from exception

    except Exception as exception:
        # Log stack trace ở server nhưng không trả raw DB/internal exception cho client.
        logger.exception("Unhandled /api/v1/chat error")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Hệ thống gặp lỗi khi xử lý câu hỏi.",
        ) from exception

if __name__ == "__main__":
    #Thêm tham số log_config= "logs\\logging_config.json" để chuyển các log của uvicorn vào tệp
    uvicorn.run("__main__:app", host="0.0.0.0", port=8000)  # log_config= "logs\\logging_config.json"