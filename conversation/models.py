from __future__ import annotations

"""
Các object nội bộ của Conversation Layer.

Không dùng Pydantic ở đây vì đây không phải API schema; dataclass nhẹ hơn và đủ dùng.
"""

from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True, slots=True)
class ConversationMessage:
    """Một message lịch sử đã hoàn thành."""

    turn_no: int
    role: str
    content: str


@dataclass(frozen=True, slots=True)
class PreviousTurnFact:
    """
    Metadata của turn trước.

    standalone_question đặc biệt hữu ích vì đã resolve các đại từ trước đó.
    Ví dụ:
        Original: "Nó đang ở đâu?"
        Standalone: "Robot AGV-01 hiện đang ở đâu?"
    """

    turn_no: int
    standalone_question: str
    route: str
    query_key: str | None
    parameters: dict | None


@dataclass(frozen=True, slots=True)
class ConversationContext:
    """Context được đưa vào QuestionContextResolver."""

    summary: str
    recent_messages: list[ConversationMessage]
    recent_facts: list[PreviousTurnFact]


@dataclass(frozen=True, slots=True)
class TurnHandle:
    """Handle của turn vừa được đăng ký."""

    turn_id: UUID
    request_id: UUID
    conversation_id: UUID
    turn_no: int


@dataclass(frozen=True, slots=True)
class BeginTurnResult:
    """
    Kết quả begin_turn().

    replay_response_json != None:
        request_id này đã hoàn thành trước đó -> không chạy Ollama/RAG nữa.
    """

    turn: TurnHandle
    replay_response_json: str | None = None