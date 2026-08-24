from __future__ import annotations

"""
===============================================================================
CHAT SERVICE
===============================================================================
Orchestrator cấp cao nhất cho multi-turn chat.

Flow:
1. begin_turn() -> save user question + idempotency/concurrency guard.
2. load_context().
3. resolve current question -> standalone question.
4. gọi QuestionAnsweringService hiện tại.
5. save assistant answer + ResponseJson.
6. thỉnh thoảng cập nhật rolling summary.
"""

import asyncio
import json
import logging
from typing import Any

from conversation.context_resolver import QuestionContextResolver
from conversation.repository import ConversationRepository
from conversation.summarizer import ConversationSummarizer

# Các schema RAG hiện có trong project của bạn.
from app.schemas import QuestionRequest, QuestionResponse

logger = logging.getLogger(__name__)


class ChatService:
    """
    Nơi điều phối một lượt chat 
    """
    def __init__(self, *, conversation_repository: ConversationRepository, question_resolver: QuestionContextResolver, question_answering_service,
                summarizer: ConversationSummarizer | None = None, recent_message_limit: int = 8, recent_fact_limit: int = 4) -> None:
        # Lưu repository
        self.conversation_repository = conversation_repository
        # Giải quyết câu hỏi, như nó đang làm gì thì sẽ tìm hiểu "nó" ở đây đang chỉ đối tượng nào
        self.question_resolver = question_resolver
        # Quy trình trả lời câu hỏi
        self.question_answering_service = question_answering_service
        # Tóm tắt nội dung cuộc trò chuyện
        self.summarizer = summarizer
        # Giới hạn tải các câu hỏi và trả lời gần đây. 8 thì có nghĩa là 4 lượt hỏi và 4 lượt trả lời
        self.recent_message_limit = recent_message_limit
        #
        self.recent_fact_limit = recent_fact_limit

    async def answer(self, request) -> QuestionResponse:
        """
        Xử lý trọn vẹn một user turn.
        """

        # ------------------------------------------------------------------
        # Đăng ký turn trước khi gọi bất kỳ LLM/RAG nào.
        # ------------------------------------------------------------------
        # Lấy chế độ trả lời câu hỏi
        mode_value = request.mode.value if hasattr(request.mode, "value") else str(request.mode)

        # Ghi dữ liệu câu hỏi vào CSDL, kiểm tra trùng lặp
        begin_result = await self.conversation_repository.begin_turn(
            request_id=request.request_id,
            conversation_id=request.conversation_id,
            tenant_id=request.tenant_id,
            user_id=request.user_id,
            question=request.question,
            mode=str(mode_value).strip().lower(),
        )

        # ------------------------------------------------------------------
        # Idempotent replay.
        # ------------------------------------------------------------------
        # Nếu người dùng bấm quá nhanh sẽ tạo cùng request_id sau khi server đã hoàn thành, trả response cũ và KHÔNG gọi Ollama/Qdrant/SQL lần nữa.
        if begin_result.replay_response_json is not None:
            return self._parse_question_response(begin_result.replay_response_json)

        # Lấy thông tin lượt hỏi đáp này
        turn = begin_result.turn

        try:
            # --------------------------------------------------------------
            # Load context chỉ từ các turn COMPLETED trước turn hiện tại.
            # --------------------------------------------------------------
            context = await self.conversation_repository.load_context(
                conversation_id=request.conversation_id,
                tenant_id=request.tenant_id,
                user_id=request.user_id,
                before_turn=turn.turn_no,
                message_limit=self.recent_message_limit,
                fact_limit=self.recent_fact_limit,
            )

            # --------------------------------------------------------------
            # 4. Resolve câu hỏi phụ thuộc history.
            # --------------------------------------------------------------
            standalone_question = await self.question_resolver.resolve(
                question=request.question,
                context=context,
            )

            # --------------------------------------------------------------
            # 5. Chuyển ChatRequest -> QuestionRequest hiện tại của RAG.
            # --------------------------------------------------------------
            # Không truyền request_id/conversation_id vào RAG core vì core
            # không cần biết storage conversation.
            rag_request = QuestionRequest(
                question=standalone_question,
                tenant_id=request.tenant_id,
                document_id=request.document_id,
                mode=request.mode,
                sql_query_key=request.sql_query_key,
                sql_parameters=dict(request.sql_parameters),
                include_debug_information=request.include_debug_information,
            )

            # --------------------------------------------------------------
            # 6. Gọi pipeline hiện tại:
            #    router -> documents/sql/hybrid -> generation.
            # --------------------------------------------------------------
            response: QuestionResponse = (
                await self.question_answering_service.answer_question(rag_request)
            )

            # --------------------------------------------------------------
            # 7. Lấy metadata SQL nếu response có.
            # --------------------------------------------------------------
            query_key: str | None = None
            parameters: dict[str, Any] | None = None

            sql_result = getattr(response, "sql_result", None)
            if sql_result is not None:
                raw_query_key = getattr(sql_result, "query_key", None)
                if isinstance(raw_query_key, str) and raw_query_key.strip():
                    query_key = raw_query_key.strip()

                # Chỉ lấy nếu SqlExecutionResponse của bạn thực sự expose field này.
                raw_parameters = getattr(sql_result, "parameters", None)
                if isinstance(raw_parameters, dict):
                    parameters = dict(raw_parameters)

            # --------------------------------------------------------------
            # 8. Serialize response để idempotent replay.
            # --------------------------------------------------------------
            response_json = self._serialize_question_response(response)

            # --------------------------------------------------------------
            # 9. Save completed turn + assistant answer atomically.
            # --------------------------------------------------------------
            await self.conversation_repository.complete_turn(
                turn=turn,
                tenant_id=request.tenant_id,
                user_id=request.user_id,
                standalone_question=standalone_question,
                route=str(response.route),
                query_key=query_key,
                parameters=parameters,
                answer=response.answer,
                response_json=response_json,
            )

            # --------------------------------------------------------------
            # 10. Rolling summary.
            # --------------------------------------------------------------
            # Chỉ chạy khi tới ngưỡng. Nếu summarizer lỗi, implementation của
            # nó sẽ log + return False, không làm mất câu trả lời chính.
            if self.summarizer is not None:
                await self.summarizer.maybe_update_summary(
                    conversation_id=request.conversation_id,
                    tenant_id=request.tenant_id,
                    user_id=request.user_id,
                )

            return response

        except asyncio.CancelledError:
            # Client disconnect / server cancellation.
            # Ta cố gắng unlock conversation bằng cách mark failed.
            await self._best_effort_fail_turn(
                turn_id=turn.turn_id,
                tenant_id=request.tenant_id,
                user_id=request.user_id,
                error_code="REQUEST_CANCELLED",
            )
            raise

        except Exception as exception:
            logger.exception(
                "Chat turn thất bại. conversation_id=%s turn_no=%s",
                request.conversation_id,
                turn.turn_no,
            )

            await self._best_effort_fail_turn(
                turn_id=turn.turn_id,
                tenant_id=request.tenant_id,
                user_id=request.user_id,
                error_code=type(exception).__name__.upper()[:100],
            )
            raise

    async def _best_effort_fail_turn(
        self,
        *,
        turn_id,
        tenant_id: str,
        user_id: str,
        error_code: str,
    ) -> None:
        """Cố mark failed nhưng không che mất exception gốc."""
        try:
            # shield giúp cleanup có cơ hội chạy ngay cả khi task ngoài bị cancel.
            changed = await asyncio.shield(
                self.conversation_repository.fail_turn(
                    turn_id=turn_id,
                    tenant_id=tenant_id,
                    user_id=user_id,
                    error_code=error_code,
                )
            )
            if not changed:
                logger.warning(f"Lượt hỏi turn_id: {turn_id} không thể đánh dấu là thất bại")
        except Exception:
            logger.exception("Không mark failed được cho ChatTurn %s", turn_id)

    @staticmethod
    def _serialize_question_response(response: QuestionResponse) -> str:
        """Hỗ trợ Pydantic v2 và fallback v1."""
        model_dump_json = getattr(response, "model_dump_json", None)
        if callable(model_dump_json):
            return model_dump_json()

        json_method = getattr(response, "json", None)
        if callable(json_method):
            return json_method()

        raise TypeError("QuestionResponse không hỗ trợ serialize JSON.")

    @staticmethod
    def _parse_question_response(raw_json: str) -> QuestionResponse:
        """
        Trả kết quả trả lời từ câu phản hồi đã có trước đây
        """
        model_validate_json = getattr(QuestionResponse, "model_validate_json", None)
        if callable(model_validate_json):
            return model_validate_json(raw_json)

        parse_raw = getattr(QuestionResponse, "parse_raw", None)
        if callable(parse_raw):
            return parse_raw(raw_json)

        # Fallback cuối nếu schema không có helper trên.
        payload = json.loads(raw_json)
        return QuestionResponse(**payload)