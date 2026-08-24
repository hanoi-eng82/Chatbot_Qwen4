from __future__ import annotations

"""
API schema dành riêng cho tầng Chat/Multi-turn.
"""

from typing import Any
from uuid import UUID
from pydantic import BaseModel, Field

from app.schemas import QuestionMode


class CreateConversationRequest(BaseModel):
    """
    Thông tin để tạo một cửa sổ chat mới.
    """

    # Demo có thể truyền tenant/user từ body.
    # Production nên lấy hai giá trị này từ JWT/SSO claims.
    tenant_id: str = Field(min_length=1, max_length=200)
    user_id: str = Field(min_length=1, max_length=200)
    title: str | None = Field(default=None, max_length=300)


class CreateConversationResponse(BaseModel):
    """
    ID của một cuộc hội thoại
    """
    conversation_id: UUID


class ChatRequest(BaseModel):
    """
    Request user gửi khi chat.

    request_id:
        UUID được frontend tạo MỘT LẦN khi user bấm Send.
        Nếu HTTP timeout và frontend retry, phải reuse request_id cũ.
    """

    request_id: UUID
    conversation_id: UUID

    # Demo: nhận từ body.
    # Production: nên override bằng identity từ token.
    tenant_id: str = Field(min_length=1, max_length=200)
    user_id: str = Field(min_length=1, max_length=200)

    question: str = Field(min_length=1, max_length=4000)

    mode: QuestionMode = QuestionMode.AUTO
    document_id: str | None = Field(default=None, max_length=500)
    sql_query_key: str | None = Field(default=None, max_length=200)

    # default_factory tránh shared mutable default.
    sql_parameters: dict[str, Any] = Field(default_factory=dict)

    include_debug_information: bool = False