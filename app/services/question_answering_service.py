from __future__ import annotations

"""
================================================

Service này điều phối toàn bộ pipeline RAG:

DOCUMENTS
---------
Question
    -> QuestionIntentRouter
    -> DenseDocumentRetriever lấy top N từ Qdrant
    -> CrossEncoderDocumentReranker chọn top K
    -> AnswerContextBuilder tạo nguồn D1...DK
    -> RagAnswerGenerator gọi Llama
    -> QuestionResponse

SQL
---
Question
    -> QuestionIntentRouter chọn predefined query_key
    -> SafeSqlServerService validate + chạy SQL/Procedure đã đăng ký
    -> AnswerContextBuilder tạo nguồn S1
    -> RagAnswerGenerator
    -> QuestionResponse

HYBRID
------
Question
    -> Document branch  ─┐
                        ├-> ghép context -> Llama -> QuestionResponse
    -> SQL branch       ─┘
"""
import asyncio
import inspect
import json
import logging
import math
import sys
import time
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Mở comment 3 dòng bên dưới mỗi khi test (Chạy trực tiếp hàm if __main__)
import os,sys
PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.append(PROJECT_DIR)

from clients.ollama_client import OllamaClient
from clients.qdrant_repository import QdrantRepository
from config import Settings, get_settings
from generation.answer_generator import RagAnswerGenerator
from generation.context_builder import AnswerContextBuilder, GenerationSource
from retrieval.models import RetrievedChunk, RerankedChunk
from retrieval.reranker import CrossEncoderDocumentReranker
from retrieval.retriever import DenseDocumentRetriever
from schemas import AnswerCitation, QuestionMode, QuestionRequest, QuestionResponse, RetrievedChunkResponse, SqlExecutionResponse
from sql.intent_router import QuestionIntentRouter, RouteDecision
from sql.query_registry import PredefinedSqlQueryRegistry
from sql.sql_service import SafeSqlServerService


# Logger của module.
logger = logging.getLogger(__name__)


# Chỉ ba route này được phép thực thi.
_ALLOWED_ROUTES = {
    "documents",
    "sql",
    "hybrid",
}


class QuestionPipelineTimeoutError(RuntimeError):
    """
    Timeout toàn bộ pipeline.
    """
class QuestionPipelineStageTimeoutError(RuntimeError):
    """
    Timeout một stage cụ thể:
    router/document/sql/generation.
    """


class QuestionAnsweringService:
    """
    Nó chỉ điều phối các component chuyên trách đã được inject vào.
    """

    def __init__(self, settings: Settings, retriever: DenseDocumentRetriever, reranker: CrossEncoderDocumentReranker, 
                intent_router: QuestionIntentRouter, sql_server_service: SafeSqlServerService, 
                context_builder: AnswerContextBuilder, answer_generator: RagAnswerGenerator) -> None:
        # Lưu cấu hình chung.
        self.settings = settings
        # Tầng dense retrieval.
        self.retriever = retriever
        # Tầng reranker.
        self.reranker = reranker
        # Router chọn documents/sql/hybrid.
        self.intent_router = intent_router
        # Service chỉ chạy predefined SQL/procedure.
        self.sql_server_service = sql_server_service
        # Ghép D1...DK / S1 thành context.
        self.context_builder = context_builder
        # Gọi Llama để tạo câu trả lời.
        self.answer_generator = answer_generator
        # Kiểm tra cấu hình ngay lúc khởi tạo.
        # Fail-fast tốt hơn đợi đến request đầu tiên mới lỗi.
        self._validate_configuration()

    # ========================================================
    # PUBLIC API
    # ========================================================

    async def answer_question(self, request: QuestionRequest) -> QuestionResponse:
        """
        Xử lý một câu hỏi hoàn chỉnh.
        """

        # Validation input từ người dùng, nếu không hợp lệ trả ngay từ đâu
        self._validate_request(request)

        # Đọc timeout tổng cho quá trình trả lời câu hỏi
        total_timeout = self._get_timeout_setting("question_answer_timeout_seconds", default=300.0, allow_none=True)

        # None nghĩa là caller chủ động tắt timeout tổng.
        if total_timeout is None:
            # Trả lời câu hỏi mà không có timeout
            return await self._answer_question_impl(request)

        try:
            # asyncio.timeout() hủy coroutine khi vượt thời gian.
            async with asyncio.timeout(total_timeout):
                return await self._answer_question_impl(request)

        except TimeoutError as exception:
            # Không đưa stack trace kỹ thuật vào answer cho người dùng.
            # Nhưng exception chain vẫn giữ để log server debug.
            raise QuestionPipelineTimeoutError(f"Quá trình xử lý câu hỏi vượt quá {total_timeout:.1f} giây.") from exception
        except Exception as exception:
            # Không đưa stack trace kỹ thuật vào answer cho người dùng.
            logger.error(f"Lỗi không xác định trong quá trình xử lý câu hỏi: {str(exception)}")
            # Nhưng exception chain vẫn giữ để log server debug.
            raise RuntimeError(f"Lỗi không xác định trong quá trình xử lý câu hỏi: {str(exception)}") from exception

    # ========================================================
    # PIPELINE CHÍNH
    # ========================================================

    async def _answer_question_impl(self, request: QuestionRequest) -> QuestionResponse:
        """
        Pipeline chính:

        1. Chuẩn hóa input.
        2. Router.
        3. Chạy documents / SQL / hybrid.
        4. Kiểm tra kết quả SQL.
        5. Build sources/context.
        6. Gọi Llama.
        7. Validate answer.
        8. Build citation.
        9. Trả QuestionResponse.
        """

        # ----------------------------------------------------
        # CHUẨN HÓA REQUEST (TIỀN XỬ LÝ ĐẦU VÀO TỪ NGƯỜI DÙNG)
        # ----------------------------------------------------
        question = self._normalize_question(request.question)
        tenant_id = self._normalize_required_string(request.tenant_id, field_name="tenant_id", maximum_characters=200)
        document_id = self._normalize_optional_string(request.document_id, field_name="document_id", maximum_characters=500)

        # ----------------------------------------------------
        # INTENT ROUTER (LỰA CHỌN CHẾ ĐỘ TRẢ LỜI CÂU HỎI)
        # ----------------------------------------------------

        # Router có timeout riêng. Timeout này phải bé hơn timeout tổng
        route_decision = await self._run_stage(
            stage_name="intent_router",
            timeout_seconds=self._get_timeout_setting("router_timeout_seconds", default=100.0),
            awaitable=self.intent_router.decide(
                question=question,
                mode=request.mode,
                explicit_query_key=request.sql_query_key,
                explicit_parameters=request.sql_parameters,
            )
        )

        # Kiểm tra output router lần nữa.
        # Đây là defense-in-depth: dù router đã validate, orchestrator vẫn không tin hoàn toàn.
        route = self._validate_route_decision(route_decision)

        logger.info("Question route=%s, query_key=%s.", route, route_decision.query_key)

        # ----------------------------------------------------
        # BƯỚC 2: CHUẨN BỊ TRẠNG THÁI HAI NHÁNH
        # ----------------------------------------------------

        # Danh sách tài liệu top K sau dense retrieval. (tìm kiếm ban đầu)
        top_documents: list[RetrievedChunk] = []
        # Top K sau rerank. (Lọc ra những tài liệu quan trọng nhất từ top_documents)
        reranked_documents: list[RerankedChunk] = []

        # Kết quả SQL.
        sql_result: (SqlExecutionResponse | None) = None

        # Notice chỉ chứa thông báo an toàn cho người dùng. Không đưa raw DB exception vào đây.
        notices: list[str] = []

        # Nếu route là document hoặc hybrid thì sẽ sử dụng tìm kiếm tài liệu
        should_search_documents = route in { "documents", "hybrid"}

        # SQL chỉ chạy nếu:
        # - route sql/hybrid;
        # - router đã chọn query_key.
        should_execute_sql = (route in {"sql", "hybrid"} and route_decision.query_key is not None)

        # ----------------------------------------------------
        # SQL ROUTE NHƯNG KHÔNG CÓ KEY (NGƯỜI DÙNG CHỈ ĐỊNH SQL NHƯNG KHÔNG CUNG CẤP KEY CỤ THỂ)
        # ----------------------------------------------------
        if (route == "sql" and not should_execute_sql):
            # Không gửi context rỗng cho Llama.
            return self._build_early_response(
                request=request,
                route=route,
                answer=(
                    "Tôi chưa xác định được truy vấn dữ liệu "
                    "phù hợp với câu hỏi. Vui lòng cung cấp thêm "
                    "thông tin cụ thể."
                ),
                insufficient_context=True,
                top_documents=[],
                reranked_documents=[],
                sql_result=None,
            )

        # HYBRID vẫn có thể chạy document-only.
        if (route == "hybrid" and not should_execute_sql):
            notices.append(
                "Không xác định được truy vấn SQL đủ an toàn; "
                "câu trả lời hiện chỉ sử dụng tài liệu."
            )

        # ----------------------------------------------------
        # BƯỚC 3: THỰC THI CÁC NHÁNH
        # ----------------------------------------------------

        if (should_search_documents and should_execute_sql):
            # HYBRID:
            # document và SQL độc lập nên chạy song song.

            # Chạy nhiệm vụ trả lời câu hỏi bằng cách tìm kiếm trong tài liệu
            document_task = self._run_stage(
                stage_name="document_pipeline",
                timeout_seconds=self._get_timeout_setting("question_document_timeout_seconds", default=120.0),
                awaitable=self._run_document_pipeline(
                    question=question,
                    tenant_id=tenant_id,
                    document_id=document_id,
                ),
            )
            # Chạy nhiệm vụ truy vấn SQL bằng cách sử dụng query_key và parameters từ router
            sql_task = self._run_stage(
                stage_name="sql_pipeline",
                timeout_seconds=self._get_timeout_setting("question_sql_timeout_seconds", default=60.0),
                awaitable=self._run_sql_pipeline(route_decision)
            )

            # return_exceptions=True: một nhánh lỗi chưa chắc phải hủy nhánh còn lại.
            document_outcome, sql_outcome = await asyncio.gather(document_task, sql_task, return_exceptions=True)

            # XỬ LÝ KẾT QUẢ NHÁNH DOCUMENT
            # BaseException là CancelledError/SystemExit/KeyboardInterrupt, không phải lỗi business thông thường.
            if isinstance(document_outcome, BaseException):
                # CancelledError/SystemExit/KeyboardInterrupt
                # không được nuốt như lỗi business thông thường.
                self._raise_if_special_exception(document_outcome)

                logger.error(
                    "Document branch thất bại trong chế độ trả lời HYBRID.",
                    exc_info=(type(document_outcome), document_outcome, document_outcome.__traceback__),
                )

                # Strict mode:
                # một branch lỗi -> toàn request lỗi.
                if not self._allow_partial_hybrid():
                    raise RuntimeError("Nhánh tài liệu của HYBRID gặp lỗi.") from document_outcome

                # Partial mode:
                # vẫn dùng SQL nếu SQL thành công.
                notices.append("Nhánh tài liệu gặp lỗi; câu trả lời có thể chỉ sử dụng dữ liệu SQL.")

            else:
                # Tuple:
                # (top_documents, reranked_documents)
                # Lấy ra danh sách tài liệu top K sau dense retrieval và top N sau rerank.
                (top_documents, reranked_documents) = document_outcome

            # XỬ LÝ NHÁNH GỌI SQL

            if isinstance(sql_outcome, BaseException):
                self._raise_if_special_exception(sql_outcome)

                # Log kỹ thuật chỉ ở server.
                logger.error(
                    "SQL branch thất bại trong chế độ trả lời HYBRID.",
                    exc_info=(type(sql_outcome), sql_outcome, sql_outcome.__traceback__)
                )

                if not self._allow_partial_hybrid():
                    raise RuntimeError("Nhánh SQL của HYBRID gặp lỗi.") from sql_outcome

                # Không đưa raw DB error vào answer.
                notices.append("Nhánh dữ liệu SQL tạm thời không khả dụng; câu trả lời có thể chỉ sử dụng tài liệu.")

            else:
                # Lấy kết quả của nhanh sql
                sql_result = sql_outcome

        elif should_search_documents:
            # DOCUMENTS route.
            (top_documents, reranked_documents) = await self._run_stage(
                stage_name="document_pipeline",
                timeout_seconds=self._get_timeout_setting("question_document_timeout_seconds", default=120.0),
                awaitable=self._run_document_pipeline(
                    question=question,
                    tenant_id=tenant_id,
                    document_id=document_id,
                )
            )

        elif should_execute_sql:
            # SQL route.
            sql_result = await self._run_stage(
                stage_name="sql_pipeline",
                timeout_seconds=self._get_timeout_setting("question_sql_timeout_seconds", default=60.0),
                awaitable=self._run_sql_pipeline(route_decision)
            )

        # ----------------------------------------------------
        # BƯỚC 4: KIỂM TRA KẾT QUẢ SQL
        # ----------------------------------------------------

        if sql_result is not None:
            # Có missing parameter.
            sql_missing_parameters = (
                not bool(getattr(sql_result, "executed", False))
                and bool(getattr(sql_result, "missing_parameters", []))
            )

            if sql_missing_parameters:
                missing_parameters = [
                    str(item).strip()
                    for item in (getattr(sql_result, "missing_parameters", []))
                    if str(item).strip()
                ]

                missing_text = ", ".join(missing_parameters)

                notice = f"Truy vấn {sql_result.query_key} cần thêm tham số: {missing_text}."

                # SQL-only:
                # không có nguồn khác -> trả sớm.
                if route == "sql":
                    return self._build_early_response(
                        request=request,
                        route=route,
                        answer=notice,
                        insufficient_context=True,
                        top_documents=top_documents,
                        reranked_documents=reranked_documents,
                        sql_result=sql_result,
                    )

                # HYBRID:
                # tài liệu vẫn có thể trả lời.
                notices.append(notice)

            # SQL service trả executed=False nhưng không phải missing param.
            elif not bool(getattr(sql_result,"executed",False)):
                # Log object để backend debug.
                logger.warning(
                    "SQL result executed=False without missing parameters. "
                    "query_key=%s",
                    getattr(sql_result, "query_key", None),
                )

                if route == "sql":
                    return self._build_early_response(
                        request=request,
                        route=route,
                        answer=(
                            "Truy vấn dữ liệu không thể thực thi. "
                            "Vui lòng thử lại hoặc kiểm tra cấu hình SQL."
                        ),
                        insufficient_context=True,
                        top_documents=top_documents,
                        reranked_documents=reranked_documents,
                        sql_result=sql_result,
                    )

                notices.append("Nhánh SQL không trả về dữ liệu có thể sử dụng.")

            # Query chạy thành công nhưng không có row.
            elif self._sql_result_is_empty(sql_result):
                if route == "sql":
                    return self._build_early_response(
                        request=request,
                        route=route,
                        answer=(
                            "Truy vấn đã thực thi thành công nhưng "
                            "không tìm thấy dữ liệu phù hợp."
                        ),
                        insufficient_context=True,
                        top_documents=top_documents,
                        reranked_documents=reranked_documents,
                        sql_result=sql_result,
                    )

                notices.append("Nhánh SQL không tìm thấy bản ghi phù hợp.")

        # ----------------------------------------------------
        # BƯỚC 5: BUILD GENERATION SOURCES
        # ----------------------------------------------------
        try:
            generation_sources = self.context_builder.build_sources(document_chunks=(reranked_documents), sql_result=sql_result)
        except Exception as exception:
            raise RuntimeError("Không thể xây dựng danh sách nguồn cho Llama.") from exception

        # build_sources phải trả list.
        if not isinstance(generation_sources,list,):
            raise TypeError("AnswerContextBuilder.build_sources() phải trả list.")

        # Không có nguồn nào:
        # không nên gọi Llama vì model có thể hallucinate.
        if not generation_sources:
            answer = ("Không tìm thấy đủ dữ liệu trong tài liệu hoặc cơ sở dữ liệu để trả lời câu hỏi này.")

            if notices:
                answer += ("\n\nLưu ý: " + " ".join(notices))

            return self._build_early_response(
                request=request,
                route=route,
                answer=answer,
                insufficient_context=True,
                top_documents=top_documents,
                reranked_documents=reranked_documents,
                sql_result=sql_result,
            )

        # ----------------------------------------------------
        # BƯỚC 6: BUILD CONTEXT TEXT
        # ----------------------------------------------------

        try:
            context_text = self.context_builder.build_context_text(generation_sources)
        except Exception as exception:
            raise RuntimeError("Không thể xây dựng context cho Llama.") from exception 

        if not isinstance(context_text, str):
            raise TypeError("AnswerContextBuilder.build_context_text() phải trả string.")

        context_text = context_text.strip()

        if not context_text:
            return self._build_early_response(
                request=request,
                route=route,
                answer=(
                    "Đã tìm thấy nguồn nhưng nội dung context rỗng; "
                    "không thể tạo câu trả lời đáng tin cậy."
                ),
                insufficient_context=True,
                top_documents=top_documents,
                reranked_documents=reranked_documents,
                sql_result=sql_result,
            )

        # Chặn context quá lớn do lỗi chunking/builder.
        maximum_context_characters = self._positive_int_setting("question_max_context_characters", default=100_000)

        if (len(context_text) > maximum_context_characters):
            raise RuntimeError(
                "Context tạo cho Llama quá lớn: "
                f"{len(context_text)} > "
                f"{maximum_context_characters} ký tự. "
                "Hãy giảm retrieval_top_k, rerank_top_k "
                "hoặc kích thước chunk."
            )

        # ----------------------------------------------------
        # BƯỚC 7: GỌI LLAMA TẠO CÂU TRẢ LỜI
        # ----------------------------------------------------

        raw_answer_output = await self._run_stage(
            stage_name="answer_generation",
            timeout_seconds=self._get_timeout_setting("question_generation_timeout_seconds", default=180.0),
            awaitable=self.answer_generator.generate_answer(
                question=question,
                context_text=context_text,
                sources=generation_sources,
            ),
        )

        # Validate structured output.
        answer_output = self._validate_answer_output(raw_answer_output)

        # Câu trả lời đã được strip trong validator.
        answer_text = answer_output["answer"]
        insufficient_context = answer_output["insufficient_context"]

        # Một nhánh HYBRID thiếu/lỗi:
        # đánh dấu context chưa hoàn chỉnh.
        if notices:
            insufficient_context = True

            answer_text = answer_text.rstrip() + "\n\nLưu ý: " + " ".join(notices)

        # ----------------------------------------------------
        # BƯỚC 8: BUILD CITATIONS
        # ----------------------------------------------------

        citations = self._build_citations(
            citation_items=(answer_output["citations"]),
            generation_sources=(generation_sources),
        )

        # ----------------------------------------------------
        # BƯỚC 9: RESPONSE
        # ----------------------------------------------------

        return QuestionResponse(
            answer= answer_text,
            route= route,
            insufficient_context= insufficient_context,
            citations=citations,
            top_five_documents= self._convert_reranked_chunks_to_response(reranked_documents ),
            sql_result= sql_result,
            top_twenty_documents=(
                self._convert_retrieved_chunks_to_response(top_documents)
                if request.include_debug_information
                else None
            )
        )

    # ========================================================
    # DOCUMENT BRANCH
    # ========================================================

    async def _run_document_pipeline(self, *, question: str, tenant_id: str, document_id: str | None) -> tuple[list[RetrievedChunk], list[RerankedChunk]]:
        """
        Chạy nhánh tìm kiếm dữ liệu cho câu trả lời dựa trên tài liệu  
        Đầu tiên tìm ra top K tài liệu từ Qdrant có liên quan đến câu hỏi, sau đó rerank top K thành top N.
        """

        # Dense retrieval từ Qdrant.
        top_documents = (
            await self.retriever.retrieve(
                question=question,
                tenant_id=tenant_id,
                document_id=document_id,
                top_k=self.settings.retrieval_top_k,
            )
        )

        if not isinstance(top_documents, list):
            raise TypeError("DenseDocumentRetriever.retrieve() phải trả list.")

        # Không có candidate: không gọi reranker vô ích.
        if not top_documents:
            logger.info("Dense retrieval không tìm thấy document candidate.")
            return [], []

        # Rerank top N thành top K.
        reranked_documents = (
            await self.reranker.rerank(
                question=question,
                candidates=top_documents,
                top_k=self.settings.rerank_top_k,
            )
        )

        if not isinstance(reranked_documents, list):
            raise TypeError("CrossEncoderDocumentReranker.rerank() phải trả list.")

        return (top_documents, reranked_documents)

    # ========================================================
    # SQL BRANCH
    # ========================================================

    async def _run_sql_pipeline(self, route_decision: RouteDecision) -> SqlExecutionResponse:
        """
        Chạy predefined query/procedure do router lựa chọn.

        Service này không nhận SQL text.
        """

        query_key = getattr(route_decision, "query_key", None)

        if (not isinstance(query_key,str,) or not query_key.strip()):
            raise RuntimeError("Không thể chạy SQL khi query_key không hợp lệ.")

        parameters = getattr(route_decision, "parameters", None)

        if parameters is None:
            parameters = {}

        if not isinstance(parameters, Mapping):
            raise TypeError("RouteDecision.parameters phải là Mapping hoặc None.")

        # Không log toàn bộ parameters để tránh lộ dữ liệu nhạy cảm.
        logger.info("Executing predefined SQL key=%s, parameter_count=%s.", query_key, len(parameters))

        return await self.sql_server_service.execute_predefined_query(query_key=query_key.strip(), parameters=dict(parameters))

    # ========================================================
    # CITATION
    # ========================================================

    def _build_citations(self, citation_items: list[dict[str, str]], generation_sources: list[GenerationSource]) -> list[AnswerCitation]:
        """
        Ghép citation label do Llama trả với metadata thật.

        Llama chỉ được citation source đã tồn tại.
        Ví dụ:
            Context có D1, D2, S1.
            Llama trả D99 -> bỏ.
        """

        # Tạo lookup không phân biệt hoa/thường.
        source_lookup = {
            str(source.source_label).strip().upper(): source
            for source in generation_sources
            if str(source.source_label).strip()
        }

        output: list[AnswerCitation] = []

        # Tránh duplicate label.
        seen_labels: set[str] = set()

        maximum_citations = self._positive_int_setting("question_max_citations", default=20)

        maximum_evidence_characters = self._positive_int_setting("question_max_citation_evidence_characters", default=2000)

        for item in citation_items:
            # Dừng khi đủ số citation.
            if len(output) >= maximum_citations:
                break

            # Item phải là object.
            if not isinstance(item, Mapping):
                continue

            # Chuẩn hóa label.
            label = str(item.get("source_label", "")).strip().upper()

            # Chuẩn hóa evidence.
            evidence = str(item.get("evidence", "" )).strip()

            # Bỏ citation thiếu dữ liệu.
            if (not label or not evidence):
                continue

            # Bỏ citation trùng.
            if label in seen_labels:
                continue

            # Chỉ source thật mới được dùng.
            source = source_lookup.get(label)

            if source is None:
                logger.warning("Bỏ citation label không tồn tại trong context: %s", label)
                continue

            # Chặn evidence quá dài.
            if (len(evidence) > maximum_evidence_characters):
                evidence = (evidence[:maximum_evidence_characters].rstrip() + "…")

            output.append(
                AnswerCitation(
                    source_label= source.source_label,
                    source_type= source.source_type,
                    source_file= source.source_file,
                    chunk_index= source.chunk_index,
                    page_numbers= source.page_numbers,
                    headings= source.headings,
                    evidence= evidence,
                )
            )

            seen_labels.add(label)

        return output

    # ========================================================
    # RESPONSE CONVERSION
    # ========================================================

    def _convert_retrieved_chunks_to_response(self, chunks: list[RetrievedChunk]) -> list[RetrievedChunkResponse]:
        """
        Dense top N -> API schema.
        """

        output: list[RetrievedChunkResponse] = []

        for chunk in chunks:
            # Ưu tiên contextualized_text.
            text_value = getattr(chunk, "contextualized_text", "") or getattr(chunk, "text", "")

            output.append(
                RetrievedChunkResponse(
                    point_id= chunk.point_id,
                    dense_score= chunk.dense_score,
                    reranker_score= None,
                    final_score= None,
                    document_id= chunk.document_id,
                    source_file= chunk.source_file,
                    chunk_index= chunk.chunk_index,
                    headings= chunk.headings,
                    page_numbers= chunk.page_numbers,
                    text= str(text_value)
                )
            )

        return output

    def _convert_reranked_chunks_to_response(self, chunks: list[RerankedChunk]) -> list[RetrievedChunkResponse]:
        """
        Top K reranked -> API schema.
        """

        output: list[RetrievedChunkResponse] = []

        for chunk in chunks:
            text_value = getattr(chunk, "contextualized_text", "") or getattr(chunk, "text", "")

            output.append(
                RetrievedChunkResponse(
                    dense_score= chunk.dense_score,
                    point_id= chunk.point_id,
                    reranker_score= chunk.reranker_score,
                    final_score= chunk.final_score,
                    document_id= chunk.document_id,
                    source_file= chunk.source_file,
                    chunk_index= chunk.chunk_index,
                    headings= chunk.headings,
                    page_numbers= chunk.page_numbers,
                    text= str(text_value)
                )
            )

        return output

    # ========================================================
    # EARLY RESPONSE
    # ========================================================

    def _build_early_response(
        self,
        *,
        request: QuestionRequest,
        route: str,
        answer: str,
        insufficient_context: bool,
        top_documents: list[RetrievedChunk],
        reranked_documents: list[RerankedChunk],
        sql_result: (SqlExecutionResponse | None),
    ) -> QuestionResponse:
        """
        Trả response sớm mà không cần gọi Llama.

        Dùng cho:
        - thiếu SQL parameter;
        - không có source;
        - SQL không có row;
        - router không chọn được key.
        """
        # Chuẩn hoá câu hỏi
        normalized_answer = str(answer).strip()

        if not normalized_answer:
            normalized_answer = ("Không có đủ dữ liệu để trả lời.")

        return QuestionResponse(
            answer=normalized_answer,
            route=route,
            insufficient_context=bool(insufficient_context),
            citations=[],
            top_five_documents= self._convert_reranked_chunks_to_response(reranked_documents),
            sql_result=sql_result,
            top_twenty_documents= self._convert_retrieved_chunks_to_response(top_documents) 
                                    if request.include_debug_information
                                    else None
        )

    # ========================================================
    # VALIDATE ROUTER OUTPUT
    # ========================================================

    def _validate_route_decision(self, route_decision: RouteDecision) -> str:
        """
        Xác thực lại lần nữa khi router trả output. Đây là defense-in-depth: router có thể validate nhưng orchestrator vẫn không tin hoàn toàn.
        1. route không được None.
        2. route phải là string hợp lệ.
        3. query_key phải là string không rỗng hoặc None.
        4. parameters phải là Mapping hoặc None.
        5. Nếu route=sql thì query_key không được None.
        6. Nếu route=documents thì query_key phải là None.
        7. Nếu route=documents thì parameters phải là empty dict.
        8. Nếu route=hybrid và query_key=None thì parameters sẽ bị bỏ qua.
        9. Nếu route=hybrid và query_key=None nhưng parameters có giá trị thì log warning.
        """

        if route_decision is None:
            raise RuntimeError("Mô hình không chọn được chế độ trả lời cho câu hỏi, trả về None.")

        # Lấy route.
        raw_route = getattr(route_decision, "route", None)

        # Hỗ trợ Enum.
        if hasattr(raw_route, "value"):
            raw_route = raw_route.value

        route = str(raw_route).strip().lower()

        if route not in _ALLOWED_ROUTES:
            raise RuntimeError(
                f"Route không hợp lệ: {route!r}. "
                f"Chỉ cho phép: {sorted(_ALLOWED_ROUTES)}."
            )

        # Lấy query key.
        query_key = getattr(route_decision, "query_key", None)

        if query_key is not None:
            if (not isinstance(query_key, str) or not query_key.strip()):
                raise RuntimeError("RouteDecision.query_key phải là string không rỗng hoặc None.")

            if len(query_key.strip()) > 200:
                raise RuntimeError(f"RouteDecision.query_key quá dài: {query_key.strip()} > 200 ký tự.")

        # SQL route nhưng query_key=None:
        # KHÔNG ném lỗi tại đây.
        #
        # Lý do:
        # _answer_question_impl() đã có early response an toàn:
        # "Tôi chưa xác định được truy vấn dữ liệu phù hợp..."
        #
        # Như vậy một output router thiếu key không làm cả API trả 500/503.
        if (route == "sql" and query_key is None):
            logger.warning(
                "Router chọn route='sql' nhưng query_key=None; service sẽ trả early response thay vì thực thi SQL không rõ ràng."
            )

        # Documents không dùng SQL.
        # Nếu router vô tình trả query_key, service sẽ bỏ qua key đó
        # vì should_execute_sql=False. Ta ghi warning để debug thay vì làm hỏng cả câu hỏi.
        if (route == "documents" and query_key is not None):
            logger.warning("Router chọn documents nhưng vẫn trả query_key=%s; query_key sẽ bị bỏ qua.", query_key)

        # Validate parameters.
        parameters = getattr(route_decision, "parameters", {})

        if parameters is None:
            parameters = {}

        if not isinstance(parameters, Mapping):
            raise RuntimeError(
                "RouteDecision.parameters phải là Mapping. Ví dụ: dict[str, str] hoặc dict[str, int] ([\"<key>\": \"<value>\"])."
            )

        # Documents không cần SQL parameters.
        # Nếu router trả thừa parameter, chúng không được thực thi vì should_execute_sql=False. Chỉ log warning.
        if (route == "documents" and parameters):
            logger.warning("Router chọn documents nhưng vẫn trả %s SQL parameter; các parameter này sẽ bị bỏ qua.", len(parameters))

        # HYBRID query_key=None nhưng lại có parameter:
        # parameter cũng không có query để bind, vì vậy chỉ log và bỏ qua.
        if (route == "hybrid" and query_key is None and parameters):
            logger.warning("Router chọn hybrid không có query_key nhưng có %s parameter; SQL branch sẽ không chạy.", len(parameters))

        # Chặn router tạo quá nhiều parameter.
        maximum_parameter_count = self._positive_int_setting("question_max_sql_parameters", default=20)

        if (len(parameters) > maximum_parameter_count):
            raise RuntimeError(f"Router trả quá nhiều SQL parameters cho phép: {len(parameters)} > {maximum_parameter_count}.")

        # Validate confidence nếu router có field này. Là giá trị đánh giá độ tin tưởng cho route này
        confidence = getattr(route_decision, "confidence", None)

        if confidence is not None:
            if isinstance(confidence, bool):
                raise RuntimeError("RouteDecision.confidence không được là bool.")

            try:
                confidence_value = float(confidence)
            except (TypeError, ValueError) as exception:
                raise RuntimeError("RouteDecision.confidence phải là số.") from exception

            if (
                not math.isfinite(confidence_value)
                or not 0.0
                <= confidence_value
                <= 1.0
            ):
                raise RuntimeError("RouteDecision.confidence phải trong [0,1].")

        return route

    # ========================================================
    # VALIDATE LLAMA ANSWER
    # ========================================================

    def _validate_answer_output(self, value: Any) -> dict[str, Any]:
        """
        Validate structured output từ RagAnswerGenerator.

        Expected:
            {
                "answer": "...",
                "insufficient_context": false,
                "citations": [...]
            }
        """

        if not isinstance(value, Mapping):
            raise TypeError("RagAnswerGenerator phải trả Mapping.")

        answer = value.get("answer")
        insufficient = value.get("insufficient_context")
        citations = value.get("citations")

        # Answer phải là string có nội dung.
        if (not isinstance(answer, str) or not answer.strip()):
            raise RuntimeError("answer_output.answer phải là string không rỗng.")

        # Tránh output bất thường cực lớn.
        maximum_answer_characters = self._positive_int_setting("question_max_answer_characters", default=50_000)

        if (len(answer) > maximum_answer_characters):
            raise RuntimeError(
                "Llama trả câu trả lời quá dài: "
                f"{len(answer)} > "
                f"{maximum_answer_characters} ký tự."
            )

        # Bắt buộc boolean thật.
        if not isinstance(insufficient, bool):
            raise RuntimeError("answer_output.insufficient_context phải là boolean.")

        # Citations phải là list.
        if not isinstance(citations, list):
            raise RuntimeError("answer_output.citations phải là list.")

        return {
            "answer": answer.strip(),
            "insufficient_context": insufficient,
            "citations": citations,
        }

    # ========================================================
    # VALIDATE REQUEST
    # ========================================================

    def _validate_request(self, request: QuestionRequest) -> None:
        """
        Tiền xử lý đầu vào từ người dùng gửi tới hệ thống
        """

        if request is None:
            raise TypeError("QuestionRequest không được là None.")

        # Lấy câu hỏi từ người dùng
        question = getattr(request, "question", None)

        if not isinstance(question, str):
            raise TypeError("Câu hỏi phải là chuỗi văn bản, không được để trống")
        # Chuẩn hoá lại câu hỏi, loại bỏ các khoảng trắng thừa
        normalized_question = self._normalize_question(question)
        
        # Lấy số lượng ký tự tối đa cho 1 câu hỏi từ cấu hình
        maximum_question_characters = self._positive_int_setting("question_max_characters", default= 4000)

        if (len(normalized_question) > maximum_question_characters):
            raise ValueError(f"Câu hỏi quá dài: {len(normalized_question)} > {maximum_question_characters} ký tự.")

        # Lấy tổ chức của người gửi, điều này phân loại tìm kiếm tài liệu trong 1 tổ chức
        self._normalize_required_string(getattr(request, "tenant_id", None), field_name="tenant_id", maximum_characters=200)

        # Nếu người dùng chỉ định tìm kiếm tài liệu trong một tài liệu cụ thể thì cần truyền id của tài liệu đó vào
        self._normalize_optional_string(getattr(request, "document_id", None), field_name="document_id", maximum_characters=500)

        # Mặc định nếu người dùng không chỉ định chế độ trả lời câu hỏi thì là hybrid
        mode = getattr(request, "mode", None)
        if mode is None:
            mode = "hybrid"

        # Hỗ trợ cả Enum và string để service vẫn an toàn
        # nếu được gọi trực tiếp ngoài FastAPI/Pydantic.
        raw_mode = (
            mode.value
            if hasattr(mode, "value")
            else mode
        )
        # Chuẩn hoá chế độ trả lời câu hỏi
        normalized_mode = str(raw_mode).strip().lower()

        # Một số Enum khi stringify có dạng QuestionMode.AUTO.
        if "." in normalized_mode:
            normalized_mode = normalized_mode.rsplit(".", 1)[-1]
        # Xác thực lại chế độ trả lời có nằm trong phạm vi cho phép không
        if normalized_mode not in { "auto", "documents", "sql", "hybrid"}:
            raise ValueError(f"Chế độ trả lời câu hỏi không phù hợp không hợp lệ: {normalized_mode!r}.")
        
        # Nếu người dùng chỉ định gọi câu truy vấn thì phải đưa ra key
        # key này tương ứng với danh sách SQL đã đăng ký thì mới gọi được
        sql_query_key = getattr(request, "sql_query_key", None)

        self._normalize_optional_string(sql_query_key, field_name="sql_query_key", maximum_characters=200)

        # Nếu họ chỉ định các tham số cho câu sql thì lấy luôn
        sql_parameters = getattr(request, "sql_parameters", None)

        if (sql_parameters is not None and not isinstance(sql_parameters, Mapping)):
            raise TypeError("Tham số cho câu truy vấn truyền vào phải là Mapping hoặc None.")

        # Xác thực tham số mà người dùng truyền vào
        if sql_parameters is not None:
            maximum_parameter_count = self._positive_int_setting("question_max_sql_parameters", default=20)

            if (len(sql_parameters) > maximum_parameter_count):
                raise ValueError("Bạn đã truyền quá nhiều tham số cho câu truy vấn. Không thể thực hiện.")

        # ---------------- DEBUG FLAG ----------------
        include_debug = getattr(request, "include_debug_information", None)

        if not isinstance(include_debug, bool):
            raise TypeError("include_debug_information phải là boolean.")

    # ========================================================
    # VALIDATE CONFIG
    # ========================================================

    def _validate_configuration(self) -> None:
        """
        Kiểm tra các Settings service sử dụng.
        """

        retrieval_top_k = self._positive_int_setting("retrieval_top_k", default=20)

        rerank_top_k = self._positive_int_setting("rerank_top_k", default=5)

        if (rerank_top_k > retrieval_top_k):
            raise ValueError("rerank_top_k không được lớn hơn retrieval_top_k.")

        # Validate partial hybrid flag.
        allow_partial = getattr(self.settings, "question_allow_partial_hybrid_results", True)

        if not isinstance(allow_partial, bool):
            raise TypeError("question_allow_partial_hybrid_results phải là boolean.")

        # Validate các timeout ngay lúc startup.
        self._get_timeout_setting("question_answer_timeout_seconds", default=300.0, allow_none=True)

        self._get_timeout_setting("router_timeout_seconds", default=60.0)

        self._get_timeout_setting("question_document_timeout_seconds", default=120.0)

        self._get_timeout_setting("question_sql_timeout_seconds", default=60.0)

        self._get_timeout_setting("question_generation_timeout_seconds", default=180.0)

    # ========================================================
    # GENERIC STAGE TIMEOUT + TIMING
    # ========================================================

    async def _run_stage(self, *, stage_name: str, timeout_seconds: float | None, awaitable: Any) -> Any:
        """
        Chạy một coroutine (là một function async) với:
        - timeout;
        - log thời gian;
        - exception message rõ stage nào lỗi.
        """
        # Bắt đầu tính thời gian thực hiện
        started_at = time.perf_counter()

        try:
            if timeout_seconds is None:
                result = await awaitable
            else:
                async with asyncio.timeout(timeout_seconds):
                    result = await awaitable

        except TimeoutError as exception:
            elapsed = (time.perf_counter() - started_at)
            logger.error("Hàm %s timeout sau %.3fs.", stage_name, elapsed)
            raise QuestionPipelineStageTimeoutError(f"Hàm {stage_name!r} vượt timeout {timeout_seconds:.1f} giây.") from exception

        elapsed = time.perf_counter() - started_at
        logger.info("Hàm %s hoàn tất trong %.3fs.", stage_name, elapsed)

        return result

    # ========================================================
    # HELPER
    # ========================================================

    def _allow_partial_hybrid(self) -> bool:
        """
        True:
            một nhánh HYBRID lỗi vẫn dùng nhánh còn lại.

        False:
            bất kỳ nhánh nào lỗi -> request lỗi.
        """

        return bool(getattr(self.settings, "question_allow_partial_hybrid_results", True))

    def _sql_result_is_empty(self, sql_result: SqlExecutionResponse) -> bool:
        """
        Kiểm tra SQL chạy thành công nhưng không có row.
        """

        executed = bool(getattr( sql_result, "executed", False))

        if not executed:
            return False

        row_count = getattr(sql_result, "row_count", None)

        rows = getattr(sql_result, "rows", None)

        if (isinstance(row_count, int) and row_count == 0):
            return True

        if (isinstance(rows, list) and not rows):
            return True

        return False

    def _raise_if_special_exception(self, exception: BaseException) -> None:
        """
        Không nuốt cancellation/system exit.

        Trong HYBRID, lỗi business thông thường có thể fallback,
        nhưng cancellation của request phải được truyền ra ngoài.
        """

        if isinstance(exception, (asyncio.CancelledError, KeyboardInterrupt, SystemExit)):
            raise exception

    def _normalize_question(self, value: str) -> str:
        """
        Chuẩn hóa câu hỏi nhưng giữ nguyên mã kỹ thuật.

        Ví dụ:
            "  Robot   AGV-01\\nđang ở đâu? "
        ->
            "Robot AGV-01 đang ở đâu?"
        """

        if not isinstance(value, str):
            raise TypeError("Câu hỏi phải là string.")

        # NFC giúp tiếng Việt về dạng Unicode thống nhất.
        normalized = unicodedata.normalize("NFC", value)

        # Không chấp nhận NULL character.
        if "\x00" in normalized:
            raise ValueError("Câu hỏi chứa ký tự NULL không hợp lệ.")

        # Gộp nhiều khoảng trắng/newline.
        normalized = " ".join(normalized.split())

        if not normalized:
            raise ValueError("Câu hỏi không được để trống.")

        return normalized

    def _normalize_required_string(self, value: Any, *, field_name: str, maximum_characters: int) -> str:
        """
        Chuẩn hóa string bắt buộc.
        """

        if not isinstance(value, str):
            raise TypeError(f"{field_name} phải là string.")

        # Chuẩn hoá unicode để giữa tiếng Việt đúng định dạng
        normalized = unicodedata.normalize("NFC", value).strip()

        if not normalized:
            raise ValueError(f"{field_name} không được rỗng.")

        if (len(normalized) > maximum_characters):
            raise ValueError(f"{field_name} quá dài: {len(normalized)} > {maximum_characters}.")

        return normalized

    def _normalize_optional_string(self, value: Any, *, field_name: str, maximum_characters: int) -> str | None:
        """
        Chuẩn hóa string tùy chọn.
        """

        if value is None:
            return None

        return self._normalize_required_string( value, field_name=field_name, maximum_characters=maximum_characters)

    def _positive_int_setting(self, name: str, *, default: int) -> int:
        """
        Lấy các giá trị được cấu hình trong setting với điều kiện số nguyên dương
        """
        # Lấy giá trị từ cấu hình
        value = getattr(self.settings, name, default)

        if (
            isinstance(value, bool)
            or not isinstance(value, int)
            or value <= 0
        ):
            raise ValueError(f"{name} phải là số nguyên lớn hơn 0.")

        return value

    def _get_timeout_setting(self, name: str, *, default: float | None, allow_none: bool = False) -> float | None:
        """
        Đọc timeout từ Settings.

        None chỉ hợp lệ khi allow_none=True.
        """

        value = getattr(self.settings, name, default)

        if value is None:
            if allow_none:
                return None

            raise ValueError(f"{name} không được là None.")

        if isinstance(value, bool):
            raise TypeError(f"{name} phải là số.")

        try:
            numeric = float(value)
        except (TypeError, ValueError) as exception:
            raise TypeError(f"{name} phải là số.") from exception

        if (not math.isfinite(numeric) or numeric <= 0):
            raise ValueError(f"{name} phải là số hữu hạn lơn hơn 0.")

        return numeric


# ============================================================
# DỰNG PIPELINE THẬT CHO __main__
# ============================================================

async def _close_if_supported(resource: Any) -> None:
    """
    Đóng resource hỗ trợ:
    - aclose()
    - close()

    Hỗ trợ cả sync và async.
    """

    if resource is None:
        return

    # Ưu tiên aclose() nếu có.
    for method_name in ("aclose", "close"):
        method = getattr(resource, method_name, None)

        if not callable(method):
            continue

        result = method()

        if inspect.isawaitable(result):
            await result

        return


async def _close_resources(resources: list[Any]) -> None:
    """
    Đóng resource theo thứ tự ngược khi tạo.
    """

    for resource in reversed(resources):
        try:
            await _close_if_supported(resource)
        except Exception:
            logger.exception("Không đóng được resource %s.", type(resource).__name__,)


def _construct_component(component_class: type[Any], dependencies: Mapping[str, Any]) -> Any:
    """
    Dựng component dựa trên tên parameter của constructor.

    Dùng cho các component có constructor hơi khác giữa các phiên bản.

    Ví dụ:
        QuestionIntentRouter(
            ollama_client=...,
            query_registry=...,
            sql_server_service=...,
            settings=...,
        )

    Nếu constructor không có settings,
    helper sẽ không truyền settings.
    """

    signature = inspect.signature(component_class)
    kwargs: dict[str, Any] = {}
    missing: list[str] = []

    for (parameter_name, parameter) in signature.parameters.items():
        # Bỏ *args/**kwargs.
        if parameter.kind in { inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD}:
            continue

        if parameter_name in dependencies:
            kwargs[parameter_name] = dependencies[parameter_name]

        elif (parameter.default is inspect.Parameter.empty):
            missing.append(parameter_name)

    if missing:
        raise RuntimeError(
            f"Không dựng được {component_class.__name__}; "
            "thiếu dependency: "
            + ", ".join(missing)
            + "."
        )

    return component_class(
        **kwargs
    )


async def _build_real_service(settings: Settings) -> tuple[QuestionAnsweringService, list[Any]]:
    """
    Dựng pipeline thật đúng MỘT lần.

    Các request test sau đó dùng chung:
    - OllamaClient;
    - QdrantRepository;
    - SafeSqlServerService / connection pool;
    - CrossEncoder reranker model.
    """

    resources: list[Any] = []

    try:
        # ---------------- OLLAMA ----------------
        ollama_client = OllamaClient(settings)
        resources.append(ollama_client)

        # ---------------- QDRANT ----------------
        qdrant_repository = QdrantRepository(settings)
        resources.append(qdrant_repository)

        # Fail-fast collection config.
        await qdrant_repository.ensure_collection()

        # ---------------- SQL ----------------
        query_registry = PredefinedSqlQueryRegistry()
        sql_server_service = SafeSqlServerService(settings=settings, query_registry=(query_registry))
        resources.append(sql_server_service)

        # Nếu phiên bản SafeSqlServerService mới có startup(),
        # có thể warm-up connection pool.
        #
        # Chỉ warm-up khi SQL đang enabled.
        startup_method = getattr(sql_server_service, "startup", None)

        if (callable(startup_method) and sql_server_service.is_enabled()):
            # Cho phép tắt warm-up trong Settings.
            warmup_sql = bool(getattr(settings, "sql_server_warmup_on_startup", False))

            if warmup_sql:
                await startup_method()

        # ---------------- DEPENDENCY MAP ----------------
        dependencies: dict[str, Any] = {
            "settings": settings,
            "ollama_client": ollama_client,
            "qdrant_repository": qdrant_repository,
            "query_registry": query_registry,
            "sql_server_service": sql_server_service
        }

        # ---------------- RETRIEVER ----------------
        retriever = _construct_component(DenseDocumentRetriever, dependencies)
        dependencies["retriever"] = retriever

        # ---------------- RERANKER ----------------
        reranker = _construct_component(CrossEncoderDocumentReranker, dependencies)
        dependencies["reranker"] = reranker

        # ---------------- ROUTER ----------------
        intent_router = _construct_component(QuestionIntentRouter, dependencies)
        dependencies["intent_router"] = intent_router

        # ---------------- CONTEXT ----------------
        context_builder = _construct_component(AnswerContextBuilder, dependencies)

        dependencies["context_builder"] = context_builder

        # ---------------- GENERATOR ----------------
        answer_generator = _construct_component(RagAnswerGenerator, dependencies)

        # ---------------- ORCHESTRATOR ----------------
        service = (
            QuestionAnsweringService(
                settings=settings,
                retriever=retriever,
                reranker=reranker,
                intent_router= intent_router,
                sql_server_service= sql_server_service,
                context_builder= context_builder,
                answer_generator= answer_generator
            )
        )

        return (service, resources)

    except Exception:
        # Startup lỗi giữa chừng:
        # đóng các resource đã tạo.
        await _close_resources(resources)
        raise


# ============================================================
# TEST THẬT - KHÔNG ARGPARSE
# ============================================================

@dataclass(frozen=True)
class RealQuestionTestCase:
    """
    Một câu hỏi test dùng dữ liệu thật.

    enabled=False:
        giữ ví dụ trong file nhưng chưa chạy.
    """

    name: str
    question: str
    tenant_id: str
    mode: QuestionMode
    document_id: str | None = None
    sql_query_key: str | None = None
    sql_parameters: (dict[str, Any] | None) = None
    include_debug: bool = False
    enabled: bool = True


# Timeout bên ngoài cho mỗi test.
# Nó là lớp bảo vệ cuối cùng ngoài timeout của service.
TEST_CASE_TIMEOUT_SECONDS = 400.0


# ============================================================
# DỮ LIỆU TEST ĐIỀN TRỰC TIẾP
# ============================================================

TEST_CASES: list[RealQuestionTestCase] = [
    # --------------------------------------------------------
    # TEST 1 - DOCUMENTS
    # --------------------------------------------------------
    #
    # Luồng:
    # Qdrant -> dense top N -> reranker top K -> Llama.
    #
    # Đây là test nên chạy đầu tiên.
    RealQuestionTestCase(
        name="DOCUMENTS - quy trình gọi robot",
        question="Làm thế nào để gọi robot?",
        tenant_id="viva_factory",
        mode=QuestionMode.DOCUMENTS,
        document_id=None,
        sql_query_key=None,
        sql_parameters={},
        include_debug=True,
        enabled=False,
    ),

    # --------------------------------------------------------
    # TEST 2 - AUTO
    # --------------------------------------------------------
    #
    # Router/Llama tự chọn documents, sql hoặc hybrid.
    RealQuestionTestCase(
        name="AUTO - router tự quyết định",
        question="Vị trí thùng A3-1 hiện đang ở đâu",
        tenant_id="viva_factory",
        mode=QuestionMode.AUTO, 
        document_id=None,
        sql_query_key=None,
        sql_parameters={},
        include_debug=True,
        enabled=True,
    ),

    # --------------------------------------------------------
    # TEST 3 - SQL
    # --------------------------------------------------------
    #
    # Bật khi registry thật có key get_robot_status.
    RealQuestionTestCase(
        name="SQL - query trạng thái robot",
        question="Robot AGV-01 hiện đang ở trạng thái nào?",
        tenant_id="viva_factory",
        mode=QuestionMode.SQL,
        document_id=None,
        sql_query_key="get_robot_status",
        sql_parameters={
            "robot_id": "AGV-01",
        },
        include_debug=False,
        enabled=False,
    ),

    # --------------------------------------------------------
    # TEST 4 - HYBRID
    # --------------------------------------------------------
    #
    # Hai nhánh chạy song song:
    # document + SQL.
    RealQuestionTestCase(
        name="HYBRID - trạng thái + quy trình xử lý",
        question=(
            "Robot AGV-01 hiện đang lỗi gì "
            "và cần kiểm tra theo quy trình nào?"
        ),
        tenant_id="viva_factory",
        mode=QuestionMode.HYBRID,
        document_id=None,
        sql_query_key=(
            "get_robot_status"
        ),
        sql_parameters={
            "robot_id": "AGV-01",
        },
        include_debug=True,
        enabled=False,
    ),
]


def _response_to_dict(response: QuestionResponse) -> dict[ str, Any]:
    """
    Hỗ trợ Pydantic v2 và v1.
    """

    model_dump = getattr(response, "model_dump", None)

    if callable(model_dump):
        return model_dump(mode="json")

    dict_method = getattr(response, "dict", None)

    if callable(dict_method):
        return dict_method()

    raise TypeError(
        "QuestionResponse không hỗ trợ "
        "model_dump() hoặc dict()."
    )


async def _run_real_test_case(service: QuestionAnsweringService, test_case: RealQuestionTestCase) -> None:
    """
    Chạy một test case thật.

    Quan trọng:
    service được truyền từ ngoài vào,
    vì vậy nhiều case dùng CHUNG pipeline.
    """

    print()
    print("#" * 100)
    print(f"TEST: {test_case.name}")
    print("#" * 100)

    # Tạo request thật.
    request = QuestionRequest(
        question= test_case.question,
        tenant_id= test_case.tenant_id,
        document_id= test_case.document_id,
        mode= test_case.mode,
        sql_query_key= test_case.sql_query_key,
        sql_parameters= dict(test_case.sql_parameters or {}),
        include_debug_information= test_case.include_debug,
    )

    print(
        json.dumps(
            {
                "question": test_case.question,
                "tenant_id": test_case.tenant_id,
                "document_id": test_case.document_id,
                "mode": (
                    test_case.mode.value
                    if hasattr(test_case.mode, "value")
                    else str(test_case.mode)
                ),
                "sql_query_key": test_case.sql_query_key,
                "sql_parameters": (test_case.sql_parameters or {}),
            },
            ensure_ascii=False,
            indent=2,
            default=str,
        )
    )

    started_at = time.perf_counter()

    try:
        # Timeout cuối cùng của test.
        response = await asyncio.wait_for(service.answer_question(request), timeout=(TEST_CASE_TIMEOUT_SECONDS))

        elapsed = time.perf_counter() - started_at

        print()
        print("=" * 100)
        print("KẾT QUẢ")
        print("=" * 100)
        print(f"Elapsed: {elapsed:.3f}s")

        print(
            json.dumps(
                _response_to_dict(response),
                ensure_ascii=False,
                indent=2,
                default=str,
            )
        )

    except asyncio.TimeoutError:
        elapsed = time.perf_counter() - started_at
        print(f"\nTEST TIMEOUT sau {elapsed:.3f}s.")

    except Exception as exception:
        elapsed = time.perf_counter() - started_at

        logger.exception("Test case %s thất bại.", test_case.name)

        print(
            json.dumps(
                {
                    "success": False,
                    "elapsed_seconds": elapsed,
                    "exception_type": type(exception).__name__,
                    "message": str(exception),
                },
                ensure_ascii=False,
                indent=2,
            )
        )


async def main() -> None:
    """
    Main test dữ liệu thật.

    Không argparse.
    Không fake retriever.
    Không fake SQL.
    Không fake Llama.

    Pipeline được dựng một lần rồi tái sử dụng.
    """

    # Cấu hình log.
    logging.basicConfig(
        level=logging.INFO,
        format=(
            "%(asctime)s | "
            "%(levelname)s | "
            "%(name)s | "
            "%(message)s"
        ),
    )

    # Giảm log HTTP/HuggingFace.
    logging.getLogger("httpx").setLevel(logging.WARNING)

    logging.getLogger("huggingface_hub").setLevel(logging.WARNING)

    # Settings thật.
    settings = get_settings()

    # Dựng pipeline một lần.
    service, resources = await _build_real_service(settings)

    try:
        # Lọc case đang bật.
        enabled_cases = [
            test_case
            for test_case
            in TEST_CASES
            if test_case.enabled
        ]

        if not enabled_cases:
            raise RuntimeError("Không có TEST_CASE nào enabled=True.")

        # Chạy tuần tự để log dễ đọc.
        #
        # Dù chạy tuần tự, model/client/pool vẫn được tái sử dụng.
        for test_case in enabled_cases:
            await _run_real_test_case(service, test_case)

    finally:
        # Dù test thành công hay lỗi,
        # resource vẫn phải đóng.
        await _close_resources(resources)


if __name__ == "__main__":
    """
    Nếu là dạng câu hỏi kép nhiệm vụ thì model chưa xử lý tốt
    Ví dụ hãy làm việc a và xử lý việc b
    2 công việc trong 1 câu hỏi, ta phải gửi câu này vào model cho nó phân tích và tách ra thành 2 câu hỏi riêng và xử lý riêng
    - làm việc a: Xử lý công việc này
    - xử lý việc b: 
    Sau đó ta gộp lại kết quả của 2 công việc này
    """
    try:
        # Chỉ dùng đúng một event loop.
        asyncio.run(main())

    except KeyboardInterrupt:
        print("Đã dừng bởi người dùng.", file=sys.stderr)

        raise SystemExit(130)

    except Exception as exception:
        logger.exception("QuestionAnsweringService test thất bại.")

        print(f"\nLỖI: {exception}", file=sys.stderr)

        raise SystemExit(1)