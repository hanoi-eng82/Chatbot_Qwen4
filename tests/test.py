"""
Ví dụ client để hiểu request_id và conversation_id.

Cài:
    pip install httpx

Chạy FastAPI trước, sau đó chạy file này.
"""

from uuid import uuid4

import httpx

BASE_URL = "http://127.0.0.1:8000"
TENANT_ID = "viva_factory"
USER_ID = "user01"


with httpx.Client(base_url=BASE_URL, timeout=300.0) as client:
    # ----------------------------------------------------------------------
    # 1. TẠO CONVERSATION
    # ----------------------------------------------------------------------
    create_response = client.post(
        "/api/v1/conversations",
        json={
            "tenant_id": TENANT_ID,
            "user_id": USER_ID,
            "title": "Kiểm tra robot AGV",
        },
    )
    create_response.raise_for_status()
    conversation_id = create_response.json()["conversation_id"]

    print("conversation_id =", conversation_id)

    # ----------------------------------------------------------------------
    # 2. TURN 1 - câu độc lập
    # ----------------------------------------------------------------------
    request_1_id = str(uuid4())

    response_1 = client.post(
        "/api/v1/chat",
        json={
            "request_id": request_1_id,
            "conversation_id": conversation_id,
            "tenant_id": TENANT_ID,
            "user_id": USER_ID,
            "question": "Robot AGV-01 hiện đang ở trạng thái nào?",
            "mode": "auto",
            "sql_parameters": {},
            "include_debug_information": False,
        },
    )
    response_1.raise_for_status()
    print("TURN 1:", response_1.json())

    # ----------------------------------------------------------------------
    # 3. TURN 2 - phụ thuộc context
    # ----------------------------------------------------------------------
    # Resolver sẽ nhìn history và cố biến:
    #     "Nó đang ở đâu?"
    # thành:
    #     "Robot AGV-01 đang ở đâu?"
    response_2 = client.post(
        "/api/v1/chat",
        json={
            "request_id": str(uuid4()),
            "conversation_id": conversation_id,
            "tenant_id": TENANT_ID,
            "user_id": USER_ID,
            "question": "Nó đang ở đâu?",
            "mode": "auto",
            "sql_parameters": {},
            "include_debug_information": False,
        },
    )
    response_2.raise_for_status()
    print("TURN 2:", response_2.json())

    # ----------------------------------------------------------------------
    # 4. IDEMPOTENCY TEST
    # ----------------------------------------------------------------------
    # Gửi LẠI đúng request_id của TURN 1.
    # Server phải replay ResponseJson cũ, không gọi Ollama lại.
    retry_response = client.post(
        "/api/v1/chat",
        json={
            "request_id": request_1_id,
            "conversation_id": conversation_id,
            "tenant_id": TENANT_ID,
            "user_id": USER_ID,
            "question": "Robot AGV-01 hiện đang ở trạng thái nào?",
            "mode": "auto",
            "sql_parameters": {},
            "include_debug_information": False,
        },
    )
    retry_response.raise_for_status()
    print("REPLAY TURN 1:", retry_response.json())