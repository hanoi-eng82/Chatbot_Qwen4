from __future__ import annotations
import json
import logging
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from conversation.models import BeginTurnResult, ConversationContext, ConversationMessage, PreviousTurnFact, TurnHandle

logger = logging.getLogger(__name__)


class ConversationNotFoundError(RuntimeError):
    """Conversation không tồn tại hoặc user không có quyền truy cập."""

class ConversationBusyError(RuntimeError):
    """Conversation đang có turn khác ở trạng thái processing."""

class DuplicateRequestInProgressError(RuntimeError):
    """Cùng request_id đã tồn tại nhưng chưa hoàn tất."""


class ConversationRepository:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession], *, stale_processing_seconds: int = 360) -> None:
        """
        Khởi tạo các kết nối tới CSDL lưu trữ hội thoại
        """
        # Lưu nhà máy session, sau này khi cần kết nối thì mới tạo các session (theo khuyến cáo từ SQLAchemy)
        self.session_factory = session_factory

        if stale_processing_seconds <= 0:
            raise ValueError("Thời gian cho quá trình xử lý phải > 0.")

        # Thời gian cho việc xử lý một turn, nếu quá thì coi như turn này bị bỏ rơi
        # Lưu ý nếu cau hỏi mất 8 phút mới hoàn thành, nhưng cài quá 6 phút là hủy bỏ thì có thể sẽ không hợp lý, cần theo dõi thực tế
        self.stale_processing_seconds = stale_processing_seconds

    async def create_conversation(self, *, tenant_id: str, user_id: str, title: str | None = None) -> UUID:
        """
        Tạo mã uuid duy nhất cho mỗi cuộc hội thoại
        """
        # Tạo ra mã uuid cho đoạn hội thoại
        conversation_id = uuid4()

        # Tạo một session kết nối tới DB
        async with self.session_factory() as session:
            # Bắt đầu một transaction mới
            async with session.begin():
                # Tạo thông tin cho một cuộc hội thoại mới
                await session.execute(
                    text(
                        """
                        INSERT INTO dbo.ChatConversation
                        (
                            ConversationId,
                            TenantId,
                            UserId,
                            Title,
                            Summary,
                            SummaryUpToTurn,
                            NextTurnNo
                        )
                        VALUES
                        (
                            :conversation_id,
                            :tenant_id,
                            :user_id,
                            :title,
                            NULL,
                            0,
                            1
                        );
                        """
                    ),
                    {
                        "conversation_id": conversation_id,
                        "tenant_id": tenant_id.strip(),
                        "user_id": user_id.strip(),
                        "title": title.strip() if isinstance(title, str) and title.strip() else None,
                    },
                )

        return conversation_id

    async def begin_turn(self, *, request_id: UUID, conversation_id: UUID, tenant_id: str, user_id: str, question: str, mode: str) -> BeginTurnResult:
        """
        Đăng ký câu hỏi của người dùng lên CSDL

        Idempotency:
        - Nếu request_id này có trạng thái `completed` thì lấy kết quả cũ, phản hồi lại
        - Nếu request_id này có trạng thái `processing` hoặc `failed` thì báo trùng lặp, vui lòng tạo id mới để đặt câu hỏi khác

        Concurrency theo conversation:
        - Filtered unique index chỉ cho một row Status='processing'.
        """

        # Trước tiên kiểm tra request_id này đã tồn tại chưa
        existing = await self._get_existing_request(request_id=request_id, tenant_id=tenant_id, user_id=user_id)

        if existing is not None:
            # ID này trước thuộc hội thoại A, nhưng giờ lại là thuộc hội thoại B, nên đây là điều bất thường
            if existing["ConversationId"] != conversation_id:
                raise ValueError("request_id đã được sử dụng cho một cuộc hội thoại khác.")
            # Kiểm tra xem trước đây có câu trả lời chưa, có rồi thì trả lại câu trả lời cũ
            return self._begin_result_from_existing(existing, request_id)

        # TẠo 1 turn_id mới
        turn_id = uuid4()

        try:
            async with self.session_factory() as session:
                async with session.begin():
                    # ------------------------------------------------------
                    #  Đánh dấu turn processing quá cũ là failed.
                    # ------------------------------------------------------
                    # DATEADD(SECOND, -360, '2026-08-24 14:00:00') Kết quả thu được là mốc thời gian cách đây 6 phút: 2026-08-24 13:54:00.
                    # T.StartedAt < '2026-08-24 13:54:00' có nghĩa là thời điểm này đã cũ, cho nó thành failed
                    await session.execute(
                        text(
                            """
                            UPDATE T
                            SET
                                T.Status = 'failed',
                                T.ErrorCode = 'STALE_PROCESSING_TURN',
                                T.CompletedAt = SYSUTCDATETIME()
                            FROM dbo.ChatTurn AS T
                            INNER JOIN dbo.ChatConversation AS C
                                ON C.ConversationId = T.ConversationId
                            WHERE
                                T.ConversationId = :conversation_id
                                AND C.TenantId = :tenant_id
                                AND C.UserId = :user_id
                                AND T.Status = 'processing'
                                AND T.StartedAt < DATEADD(
                                    SECOND,
                                    0 - :stale_seconds,
                                    SYSUTCDATETIME()
                                );
                            """
                        ),
                        {
                            "conversation_id": conversation_id,
                            "tenant_id": tenant_id,
                            "user_id": user_id,
                            "stale_seconds": self.stale_processing_seconds,
                        },
                    )

                    # ------------------------------------------------------
                    # Cấp TurnNo atomically và lấy ra giá trị turn hiện tại
                    # ------------------------------------------------------
                    turn_result = await session.execute(
                        text(
                            """
                            UPDATE dbo.ChatConversation
                            SET
                                NextTurnNo = NextTurnNo + 1,
                                UpdatedAt = SYSUTCDATETIME()
                            OUTPUT inserted.NextTurnNo - 1 AS TurnNo
                            WHERE
                                ConversationId = :conversation_id
                                AND TenantId = :tenant_id
                                AND UserId = :user_id;
                            """
                        ),
                        {
                            "conversation_id": conversation_id,
                            "tenant_id": tenant_id,
                            "user_id": user_id,
                        },
                    )

                    turn_no = turn_result.scalar_one_or_none()

                    if turn_no is None:
                        raise ConversationNotFoundError(
                            "Không tìm thấy hội thoại hoặc người dùng không có quyền truy cập."
                        )

                    # ------------------------------------------------------
                    # Thêm dữ liệu chat turn này vào CSDL
                    # ------------------------------------------------------
                    await session.execute(
                        text(
                            """
                            INSERT INTO dbo.ChatTurn
                            (
                                TurnId,
                                ConversationId,
                                RequestId,
                                TurnNo,
                                OriginalQuestion,
                                Mode,
                                Status
                            )
                            VALUES
                            (
                                :turn_id,
                                :conversation_id,
                                :request_id,
                                :turn_no,
                                :question,
                                :mode,
                                'processing'
                            );
                            """
                        ),
                        {
                            "turn_id": turn_id,
                            "conversation_id": conversation_id,
                            "request_id": request_id,
                            "turn_no": turn_no,
                            "question": question,
                            "mode": mode,
                        },
                    )

                    # ------------------------------------------------------
                    # Thêm nội dung câu hỏi vào chat message
                    # ------------------------------------------------------
                    await session.execute(
                        text(
                            """
                            INSERT INTO dbo.ChatMessage
                            (
                                MessageId,
                                ConversationId,
                                TurnId,
                                TurnNo,
                                Role,
                                Content
                            )
                            VALUES
                            (
                                :message_id,
                                :conversation_id,
                                :turn_id,
                                :turn_no,
                                'user',
                                :content
                            );
                            """
                        ),
                        {
                            "message_id": uuid4(),
                            "conversation_id": conversation_id,
                            "turn_id": turn_id,
                            "turn_no": turn_no,
                            "content": question,
                        },
                    )

            return BeginTurnResult(
                turn=TurnHandle(
                    turn_id=turn_id,
                    request_id=request_id,
                    conversation_id=conversation_id,
                    turn_no=int(turn_no),
                )
            )

        except IntegrityError as exception:
            # Hai trường hợp phổ biến:
            # 1. cùng request_id race;
            # 2. conversation đã có processing turn khác.
            logger.info("Xảy ra lỗi khi bắt đầu lượt hỏi đáp với request_id=%s. Lỗi: %s", request_id, str(exception))

            existing_after_race = await self._get_existing_request(request_id=request_id, tenant_id=tenant_id, user_id=user_id)

            if existing_after_race is not None:
                if existing_after_race["ConversationId"] != conversation_id:
                    raise ValueError("request_id đã được sử dụng cho một hội thoại khác.")
                return self._begin_result_from_existing(existing_after_race, request_id)

            raise # ConversationBusyError("Conversation đang xử lý một câu hỏi khác. Hãy chờ câu hỏi trước hoàn tất.") from exception

    async def _get_existing_request(self, *, request_id: UUID, tenant_id: str, user_id: str) -> dict | None:
        """
        Kiểm tra một request_id đã từng được gọi tới máy chủ trước đây chưa  
        Tránh trường hợp người dùng thao tác nhanh, bấm 2 lần gửi cùng 1 request_id  
        """
        async with self.session_factory() as session:
            result = await session.execute(
                text(
                    """
                    SELECT TOP (1)
                        T.TurnId,
                        T.ConversationId,
                        T.TurnNo,
                        T.Status,
                        T.ResponseJson
                    FROM dbo.ChatTurn AS T
                    INNER JOIN dbo.ChatConversation AS C
                        ON C.ConversationId = T.ConversationId
                    WHERE
                        T.RequestId = :request_id
                        AND C.TenantId = :tenant_id
                        AND C.UserId = :user_id;
                    """
                ),
                {
                    "request_id": request_id,
                    "tenant_id": tenant_id,
                    "user_id": user_id,
                },
            )

            row = result.mappings().first()
            return dict(row) if row is not None else None

    def _begin_result_from_existing(self, row: dict, request_id: UUID) -> BeginTurnResult:
        """
        Kiểm tra nếu trùng request_id trước đây:  
        - Nếu request này đã hoàn thành, có câu trả lời thì lấy câu trả lời trước đây
        - Nếu request này đang xử lý, thông báo người dùng không chạy lại cùng 1 id
        - Nếu requets này lỗi, thông báo người dùng tạo request id mới rồi mới đặt lại câu hỏi  
        Tuy nhiên nếu:  
        ```python 
        request_id = R100
        question = Robot AGV-01 ở đâu?
        ```
        Sau đó:  
        ```python
        request_id = R100
        question = Pallet P-20 ở đâu?
        ```
        Thì khi request 1 thành công, người dùng gọi tiếp request 2 nhưng trùng request_id thì model tự lấy câu trả lời của request 1 để trả lời cho câu hỏi 2  
        Cần phải so sánh nội dung câu hỏi, nếu trùng thì mới được phép trả lại phần hồi cũ (sử dụng hash để so sánh nội dung 1 và 2)
        """
        # Thông tin của turn cũ
        turn = TurnHandle(
            turn_id=row["TurnId"],
            request_id=request_id,
            conversation_id=row["ConversationId"],
            turn_no=int(row["TurnNo"]),
        )
        # Lấy trạng thái của turn cũ
        status = str(row["Status"])

        if status == "completed":
            if row.get("ResponseJson"):
                return BeginTurnResult(turn=turn, replay_response_json=str(row["ResponseJson"]))

            raise RuntimeError("Câu hỏi này đã hoàng thành nhưng câu trả lời từ model bị thiếu.")

        if status == "processing":
            raise DuplicateRequestInProgressError("RequestID này đang được xử lý. Không chạy lại cùng request_id.")

        # Request cũ failed: caller nên tạo request_id MỚI nếu muốn retry.
        raise RuntimeError("RequestId này đã từng thất bại. Hãy tạo request_id mới để thử lại.")

    async def load_context(self, *, conversation_id: UUID, tenant_id: str, user_id: str, before_turn: int, message_limit: int = 8, fact_limit: int = 4) -> ConversationContext:
        """
        Lấy summary + recent completed messages + recent completed turn facts.
        """

        if message_limit <= 0 or fact_limit <= 0:
            raise ValueError("message_limit và fact_limit phải > 0.")

        if message_limit > 100:
            raise ValueError("Số lượng tin nhắn tổng hợp nội dung quá lớn")

        async with self.session_factory() as session:
            # --------------------------------------------------------------
            # Nội dung tổng quát của các lượt trò chuyện trước đó
            # --------------------------------------------------------------
            summary_result = await session.execute(
                text(
                    """
                    SELECT Summary
                    FROM dbo.ChatConversation
                    WHERE
                        ConversationId = :conversation_id
                        AND TenantId = :tenant_id
                        AND UserId = :user_id;
                    """
                ),
                {
                    "conversation_id": conversation_id,
                    "tenant_id": tenant_id,
                    "user_id": user_id,
                },
            )

            summary_row = summary_result.first()
            if summary_row is None:
                raise ConversationNotFoundError("Không tìm thấy hội thoại.")

            # Lấy nội dung summary lưu trữ, hoặc nếu bắt đầu hội thoại thì summary là rỗng
            summary = str(summary_row[0] or "")

            # --------------------------------------------------------------
            # Lấy các tin nhắn gần đây, không bao gồm turn này
            # --------------------------------------------------------------
            message_result = await session.execute(
                text(
                    """
                    SELECT TOP (:message_limit)
                        M.TurnNo,
                        M.Role,
                        M.Content,
                        M.CreatedAt
                    FROM dbo.ChatMessage AS M
                    INNER JOIN dbo.ChatTurn AS T
                        ON T.TurnId = M.TurnId
                    INNER JOIN dbo.ChatConversation AS C
                        ON C.ConversationId = M.ConversationId
                    WHERE
                        M.ConversationId = :conversation_id
                        AND C.TenantId = :tenant_id
                        AND C.UserId = :user_id
                        AND M.TurnNo < :before_turn
                        AND T.Status = 'completed'
                    ORDER BY
                        M.TurnNo DESC,
                        M.CreatedAt DESC;
                    """
                ),
                {
                    "message_limit": message_limit,
                    "conversation_id": conversation_id,
                    "tenant_id": tenant_id,
                    "user_id": user_id,
                    "before_turn": before_turn,
                },
            )

            message_rows = list(message_result.mappings().all())
            message_rows.reverse()  # oldest -> newest cho LLM

            recent_messages = [
                ConversationMessage(
                    turn_no=int(row["TurnNo"]),
                    role=str(row["Role"]),
                    content=str(row["Content"]),
                )
                for row in message_rows
            ]

            # --------------------------------------------------------------
            # 3. Recent facts
            # --------------------------------------------------------------
            fact_result = await session.execute(
                text(
                    """
                    SELECT TOP (:fact_limit)
                        T.TurnNo,
                        T.StandaloneQuestion,
                        T.Route,
                        T.QueryKey,
                        T.ParametersJson
                    FROM dbo.ChatTurn AS T
                    INNER JOIN dbo.ChatConversation AS C
                        ON C.ConversationId = T.ConversationId
                    WHERE
                        T.ConversationId = :conversation_id
                        AND C.TenantId = :tenant_id
                        AND C.UserId = :user_id
                        AND T.TurnNo < :before_turn
                        AND T.Status = 'completed'
                    ORDER BY T.TurnNo DESC;
                    """
                ),
                {
                    "fact_limit": fact_limit,
                    "conversation_id": conversation_id,
                    "tenant_id": tenant_id,
                    "user_id": user_id,
                    "before_turn": before_turn,
                },
            )

            fact_rows = list(fact_result.mappings().all())
            fact_rows.reverse()

            raw_parameters = fact_rows["ParametersJson"]

            try:
                parameters = json.loads(raw_parameters) if raw_parameters else {} 
            except json.JSONDecodeError:
                logger.warning(...)
                parameters = {}

            recent_facts = [
                PreviousTurnFact(
                    turn_no=int(row["TurnNo"]),
                    standalone_question=str(row["StandaloneQuestion"] or ""),
                    route=str(row["Route"] or ""),
                    query_key=(str(row["QueryKey"]) if row["QueryKey"] is not None else None),
                    parameters = parameters
                )
                for row in fact_rows
            ]

            return ConversationContext(
                summary=summary,
                recent_messages=recent_messages,
                recent_facts=recent_facts,
            )

    async def complete_turn(self, *, turn: TurnHandle, tenant_id: str, user_id: str, standalone_question: str,
                            route: str, query_key: str | None, parameters: dict | None, answer: str, response_json: str) -> None:
        """
        Đánh dấu kết thúc một lượt hỏi thành công
        """
        # Chuyển các tham số của câu truy vấn từ json thành chuỗi
        parameters_json = json.dumps(parameters or {}, ensure_ascii=False)

        # Chuẩn hóa router
        route = str(route).strip().lower()

        if route not in {"documents", "sql", "hybrid"}:
            raise ValueError(f"route không hợp lệ: {route!r}")

        async with self.session_factory() as session:
            async with session.begin():
                # Cập nhật turn là đã hoàn thành
                update_result = await session.execute(
                    text(
                        """
                        UPDATE T
                        SET
                            T.StandaloneQuestion = :standalone_question,
                            T.Route = :route,
                            T.QueryKey = :query_key,
                            T.ParametersJson = :parameters_json,
                            T.ResponseJson = :response_json,
                            T.Status = 'completed',
                            T.CompletedAt = SYSUTCDATETIME()
                        FROM dbo.ChatTurn AS T
                        INNER JOIN dbo.ChatConversation AS C
                            ON C.ConversationId = T.ConversationId
                        WHERE
                            T.TurnId = :turn_id
                            AND T.Status = 'processing'
                            AND C.TenantId = :tenant_id
                            AND C.UserId = :user_id;
                        """
                    ),
                    {
                        "standalone_question": standalone_question,
                        "route": route,
                        "query_key": query_key,
                        "parameters_json": parameters_json,
                        "response_json": response_json,
                        "turn_id": turn.turn_id,
                        "tenant_id": tenant_id,
                        "user_id": user_id,
                    },
                )

                if update_result.rowcount != 1:
                    raise RuntimeError("Không thể đánh dấu hoàn thành lượt câu hỏi: turn không còn processing hoặc quyền truy cập không hợp lệ.")

                await session.execute(
                    text(
                        """
                        INSERT INTO dbo.ChatMessage
                        (
                            MessageId,
                            ConversationId,
                            TurnId,
                            TurnNo,
                            Role,
                            Content
                        )
                        VALUES
                        (
                            :message_id,
                            :conversation_id,
                            :turn_id,
                            :turn_no,
                            'assistant',
                            :answer
                        );
                        """
                    ),
                    {
                        "message_id": uuid4(),
                        "conversation_id": turn.conversation_id,
                        "turn_id": turn.turn_id,
                        "turn_no": turn.turn_no,
                        "answer": answer,
                    },
                )

                await session.execute(
                    text(
                        """
                        UPDATE dbo.ChatConversation
                        SET UpdatedAt = SYSUTCDATETIME()
                        WHERE ConversationId = :conversation_id
                            AND TenantId = :tenant_id
                            AND UserId = :user_id;
                        """
                    ),
                    {
                        "conversation_id": turn.conversation_id,
                        "tenant_id": tenant_id,
                        "user_id": user_id
                    },
                )

    async def fail_turn(self, *, turn_id: UUID, tenant_id: str, user_id: str, error_code: str) -> bool:
        """
        Đánh dấu turn processing thành failed
        """
        # Lấy thông tin lỗi
        safe_error_code = str(error_code).strip()[:100] or "UNKNOWN_ERROR"

        # Bắt đầu một transaction cập nhật dữ liệu
        async with self.session_factory() as session:
            async with session.begin():
                # Cập nhật thất bại cho row này
                result = await session.execute(
                    text(
                        """
                        UPDATE T
                        SET
                            T.Status = 'failed',
                            T.ErrorCode = :error_code,
                            T.CompletedAt = SYSUTCDATETIME()
                        FROM dbo.ChatTurn AS T
                        INNER JOIN dbo.ChatConversation AS C
                            ON C.ConversationId = T.ConversationId
                        WHERE
                            T.TurnId = :turn_id
                            AND T.Status = 'processing'
                            AND C.TenantId = :tenant_id
                            AND C.UserId = :user_id;
                        """
                    ),
                    {
                        "error_code": safe_error_code,
                        "turn_id": turn_id,
                        "tenant_id": tenant_id,
                        "user_id": user_id,
                    },
                )

                if result is None:
                    return False

                # Cập nhật thông tin cho ChatConversioin biết vừa có người cập nhật
                await session.execute(
                    text(
                        """
                        UPDATE dbo.ChatConversation
                        SET
                            UpdatedAt =
                                SYSUTCDATETIME()
                        WHERE
                            ConversationId =
                            (
                                SELECT ConversationId
                                FROM dbo.ChatTurn
                                WHERE TurnId = :turn_id
                            );
                        """
                    ),
                    {
                        "turn_id": turn_id
                    },
                )

                return True

    async def get_summary_batch(self, *, conversation_id: UUID, tenant_id: str, user_id: str, keep_recent_turns: int, trigger_unsummarized_turns: int) -> tuple[str, int, int, list[ConversationMessage]] | None:
        """
        Xác định có cần tổng hợp nội dung đoạn hội thoại không, và lấy message cần tóm tắt  
        - keep_recent_turns (8): Là giữ lại nguyên văn 8 đoạn hỏi đáp gần nhất
        - trigger_unsummarized_turns: Phải có bao nhiêu turn chưa summary thì mới gọi summarizer
        """

        async with self.session_factory() as session:
            state_result = await session.execute(
                text(
                    """
                    SELECT
                        C.Summary,
                        C.SummaryUpToTurn,
                        ISNULL(X.MaxCompletedTurn, 0) AS MaxCompletedTurn
                    FROM dbo.ChatConversation AS C
                    OUTER APPLY
                    (
                        SELECT MAX(T.TurnNo) AS MaxCompletedTurn
                        FROM dbo.ChatTurn AS T
                        WHERE
                            T.ConversationId = C.ConversationId
                            AND T.Status = 'completed'
                    ) AS X
                    WHERE
                        C.ConversationId = :conversation_id
                        AND C.TenantId = :tenant_id
                        AND C.UserId = :user_id;
                    """
                ),
                {
                    "conversation_id": conversation_id,
                    "tenant_id": tenant_id,
                    "user_id": user_id,
                },
            )

            state = state_result.mappings().first()
            if state is None:
                raise ConversationNotFoundError("Không tìm thấy conversation.")

            summary_up_to = int(state["SummaryUpToTurn"])
            max_completed = int(state["MaxCompletedTurn"])

            unsummarized = max_completed - summary_up_to
            if unsummarized < trigger_unsummarized_turns:
                return None

            # Luôn giữ một số turn mới nguyên văn.
            target = max_completed - keep_recent_turns
            if target <= summary_up_to:
                return None

            message_result = await session.execute(
                text(
                    """
                    SELECT
                        M.TurnNo,
                        M.Role,
                        M.Content,
                        M.CreatedAt
                    FROM dbo.ChatMessage AS M
                    INNER JOIN dbo.ChatTurn AS T
                        ON T.TurnId = M.TurnId
                    WHERE
                        M.ConversationId = :conversation_id
                        AND M.TurnNo > :summary_up_to
                        AND M.TurnNo <= :target
                        AND T.Status = 'completed'
                    ORDER BY
                        M.TurnNo ASC,
                        M.CreatedAt ASC;
                    """
                ),
                {
                    "conversation_id": conversation_id,
                    "summary_up_to": summary_up_to,
                    "target": target,
                },
            )

            messages = [
                ConversationMessage(
                    turn_no=int(row["TurnNo"]),
                    role=str(row["Role"]),
                    content=str(row["Content"]),
                )
                for row in message_result.mappings().all()
            ]

            if not messages:
                return None

            return (
                str(state["Summary"] or ""),
                summary_up_to,
                target,
                messages,
            )

    async def update_summary_optimistic(self, *, conversation_id: UUID, tenant_id: str, user_id: str, expected_summary_up_to: int, new_summary_up_to: int, new_summary: str) -> bool:
        """
        Chỉ update nếu SummaryUpToTurn vẫn đúng bằng expected value.
        Nếu worker khác đã cập nhật trước, rowcount=0 và ta bỏ kết quả cũ.
        """
        if new_summary_up_to <= expected_summary_up_to:
            raise ValueError(
                "new_summary_up_to phải lớn hơn expected."
            )

        async with self.session_factory() as session:
            async with session.begin():
                result = await session.execute(
                    text(
                        """
                        UPDATE dbo.ChatConversation
                        SET
                            Summary = :new_summary,
                            SummaryUpToTurn = :new_summary_up_to,
                            UpdatedAt = SYSUTCDATETIME()
                        WHERE
                            ConversationId = :conversation_id
                            AND TenantId = :tenant_id
                            AND UserId = :user_id
                            AND SummaryUpToTurn = :expected_summary_up_to;
                        """
                    ),
                    {
                        "new_summary": new_summary,
                        "new_summary_up_to": new_summary_up_to,
                        "conversation_id": conversation_id,
                        "tenant_id": tenant_id,
                        "user_id": user_id,
                        "expected_summary_up_to": expected_summary_up_to,
                    },
                )

                return result.rowcount == 1