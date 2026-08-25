Xây dựng kiến trúc Hybrid Search
Cấu trúc này dùng để xử lý hai loại câu hỏi như sau:  
Lọai câu hỏi 1:  
Các câu hỏi có chứa mã kỹ thuật
```bash
return_in_muji lỗi ở đâu?
usp_wms_custom_in_submit thiếu điều kiện gì?
Pallet F3-29 bị trả sai vị trí vì sao?
```
Khi dữ liệu có nhiều mã kỹ thuật như `return_in_muji`, `J3-5`, `F3-29`, `usp_wms_custom_agv_api` thì nó sẽ tìm kiếm theo những từ khoá này theo `BM25 Keyword Search` sẽ cho ra kết quả tốt hơn.  
Các câu hỏi tự nhiên :  
```bash
Khi hàng trả về kho thì xử lý như thế nào?
Tại sao robot không chạy dù đang rảnh?
Quy trình nhập hàng gồm những bước nào?
```
Khi người dùng hỏi những câu hỏi tự nhiên như trên, vif nó không chứa các từ khoá đúng như trong tài liệu thì ta sử dụng `vector keyword` sẽ mang lại kết quả tốt hơn.  


Ta có kiến trúc tổng thể như sau:  
```bash
User Question
    ↓
Normalize Query
    ↓
BM25 Search        Qdrant Vector Search
    ↓                    ↓
Top 30             Top 30
    ↓                    ↓
        RRF Fusion
             ↓
        Top 5–8 chunks
             ↓
        Build Context
             ↓
        LLM Answer
             ↓
        Trả lời + nguồn
```
Ví dụ như sau:  
```bash
Câu hỏi:
"Tại sao return_in_muji không submit được?"

BM25 sẽ tìm tốt:
- return_in_muji
- submit
- stockType
- usp_wms_custom_in_submit

Vector sẽ tìm tốt:
- lỗi trả hàng
- quy trình Return In
- điều kiện submit dữ liệu

RRF sẽ gộp 2 danh sách lại.
LLM chỉ trả lời dựa trên context đã gộp.
```

# OLLAMA
Để sử dụng những AI, ta cần một nơi quản lý nó, gọi là OLLAMA


Tải mô hình `llama 3.1b`:  
```bash
ollama pull llama3.1:8b
```
Tải mô hình `embedding`:  
```bash
ollama pull nomic-embed-text-v2-moe
```

Sau đó chạy mô hình:  
```bash
ollama run llama3.1:8b
```


# Chạy code

Cài đặt môi trường ảo trên `MacOS` hoặc `Windows`:  
```python
# Tạo môi trường Python riêng cho dự án
# MacOS
python3 -m venv .llama_venv --prompt="venv llama"
# Windows
python -m venv .llama_venv --prompt="venv llama"
```
Sau đó kích hoạt môi trường ảo  
```python
# Kích hoạt môi trường ảo trên MacOS
source .venv/bin/activate
# Kích hoạt môi trường ảo trên Win
.llama_venv\Scripts\activate
```
Tiến hành cài đặt các thư viện cần thiết  
```python
# Trên MacOS
python3 -m pip install -r requirements.txt
# Trên Win
python -m pip install -r requirements.txt
```

Cài đa

```python
python3 chunk/embedding_chunk.py ingest --chunks "./outputs/farbic_warehouse_document.chunks.jsonl" --tenant-id "wms" --remove-old-versions
```
thiết lập tên người dùng Git toàn cục.
git config --global user.name "{Tên_Của_Bạn}"
thiết lập email người dùng Git toàn cục.
git config --global user.email "{email_của_bạn@example.com}"
sửa lại commit gần nhất,
đặt lại tác giả của commit theo cấu hình vừa thiết lập,
giữ nguyên nội dung thông điệp commit.
git commit --amend --reset-author --no-edit




# Thiết lập Database
## 1. Bảng lưu trữ nội dung chính của cuộc hội thoại

Ta tạo bảng `ChatConversation`  

| Field                  | Ý nghĩa                          |
| ---------------------- | -------------------------------  |
| ConversationId         | ID duy nhất của cửa sổ hội thoại |
| TenantId               | Công ty sở hữu conversation      |
| UserId                 | Người tạo conversation này       |
| Title                  | Tiêu đề hội thoại                |
| Summary                | Tóm tắt lịch sử hội thoại cũ     |
| SummaryUpToTurn        | Nội dung tóm tắt đã tới lượt nào |
| NextTurnNo             | Lượt tiếp theo sẽ là bao nhiêu   |
| CreatedAt              | thời gian tạo                    |
| UpdatedAt              | cập nhật cuối                    |
| RowVersion             | Phiên bản của đoạn hội thoại     |


```SQL
CREATE TABLE dbo.ChatConversation
(
    ConversationId UNIQUEIDENTIFIER NOT NULL,
    TenantId NVARCHAR(200) NOT NULL,
    UserId NVARCHAR(200) NOT NULL,
    Title NVARCHAR(300) NULL,
    Summary NVARCHAR(MAX) NULL,
    SummaryUpToTurn INT NOT NULL
        CONSTRAINT DF_ChatConversation_SummaryUpToTurn
        DEFAULT 0,
    -- Không dùng SELECT MAX(TurnNo) + 1 vì sẽ race
    -- khi hai request chạy đồng thời.
    NextTurnNo INT NOT NULL
        CONSTRAINT DF_ChatConversation_NextTurnNo
        DEFAULT 1,
    CreatedAt DATETIME2(7) NOT NULL
        CONSTRAINT DF_ChatConversation_CreatedAt
        DEFAULT SYSUTCDATETIME(),
    UpdatedAt DATETIME2(7) NOT NULL
        CONSTRAINT DF_ChatConversation_UpdatedAt
        DEFAULT SYSUTCDATETIME(),

    -- SQL Server tự tăng mỗi lần row được update.
    -- Có thể dùng cho optimistic concurrency.
    RowVersion ROWVERSION NOT NULL,

    CONSTRAINT PK_ChatConversation
        PRIMARY KEY (ConversationId)
);
```
Sau đó ta tạo index  
```SQL
CREATE INDEX IX_ChatConversation_Tenant_User
ON dbo.ChatConversation
(
    TenantId,
    UserId,
    UpdatedAt DESC
);
```
## 2. Bảng lưu trữ câu hỏi

Ta tạo bảng `chat_turn`, bảng này sẽ lưu nội dung của một câu hỏi, mỗi câu hỏi sẽ là 1 turn  

| Field               | Ý nghĩa                         |
| ---------------     | ------------------------------- |
| TurnId              | ID của turn                     |
| ConversationId      | Conversation chứa turn này      |
| RequestId           | ID request từ frontend          |
| TurnNo              | Thứ tự câu hỏi trong hội thoại  |
| OriginalQuestion    | Câu hỏi gốc của user            |
| StandaloneQuestion  | Câu hỏi đã được chuẩn hóa       |
| Mode                | Chế độ trả lời câu hỏi          |
| Route               | Router quyết định               |
| QueryKey            | Từ khóa câu truy vấn nếu có     |
| ParametersJson      | Tham số cho câu truy vấn        |
| RouterConfidence    | Điểm số đánh giá cho router     |
| Status              | Trạng thái xử lý câu hỏi        |
| ErrorCode           | Mã lỗi nếu thất bại             |
| StartedAt           | Thời gian bắt đầu câu hỏi       |
| CompletedAt         | Thời gian trả lời xong câu hỏi  |


```SQL
CREATE TABLE dbo.ChatTurn
(
    TurnId UNIQUEIDENTIFIER NOT NULL,
    ConversationId UNIQUEIDENTIFIER NOT NULL,
    -- Dùng để chống frontend retry tạo trùng câu hỏi.
    RequestId UNIQUEIDENTIFIER NOT NULL,
    TurnNo INT NOT NULL,.
    OriginalQuestion NVARCHAR(4000) NOT NULL,
    -- Ví dụ:
    -- "Nó đang ở đâu?" -> "Robot AGV-01 hiện đang ở đâu?"
    StandaloneQuestion NVARCHAR(4000) NULL,
    Mode VARCHAR(20) NOT NULL,
    Route VARCHAR(20) NULL,
    QueryKey NVARCHAR(200) NULL,
    ParametersJson NVARCHAR(MAX) NULL,
    RouterConfidence DECIMAL(5,4) NULL,
    Status VARCHAR(20) NOT NULL,
    ErrorCode VARCHAR(100) NULL,
    StartedAt DATETIME2(7) NOT NULL
        CONSTRAINT DF_ChatTurn_StartedAt
        DEFAULT SYSUTCDATETIME(),
    CompletedAt DATETIME2(7) NULL,

    CONSTRAINT PK_ChatTurn
        PRIMARY KEY (TurnId),

    CONSTRAINT FK_ChatTurn_Conversation
        FOREIGN KEY (ConversationId)
        REFERENCES dbo.ChatConversation(ConversationId),

    CONSTRAINT CK_ChatTurn_Status
        CHECK (Status IN ('processing', 'completed', 'failed')),

    CONSTRAINT CK_ChatTurn_Route
        CHECK (
            Route IS NULL
            OR Route IN ('documents', 'sql', 'hybrid')
        ),

    -- Một conversation không được có hai turn cùng số.
    CONSTRAINT UQ_ChatTurn_Conversation_Turn
        UNIQUE (ConversationId, TurnNo),

    -- Một HTTP request không được tạo hai turn.
    CONSTRAINT UQ_ChatTurn_RequestId
        UNIQUE (RequestId)
);
```
Ta tạo index để đọc lịch sử câu hỏi
```SQL
CREATE INDEX IX_ChatTurn_Conversation_Recent
ON dbo.ChatTurn
(
    ConversationId,
    TurnNo DESC
)
INCLUDE
(
    Status,
    StandaloneQuestion,
    Route,
    QueryKey,
    ParametersJson
);
```

SQL tạo bảng:  
```bash
/*
===============================================================================
CHAT CONVERSATION TABLES FOR SQL SERVER
===============================================================================
Mục tiêu:
- Lưu lịch sử hội thoại bền vững.
- Chống request retry tạo dữ liệu trùng.
- Chỉ cho phép một turn ở trạng thái processing trong mỗi conversation.
- Lưu response JSON để replay idempotent.
- Hỗ trợ rolling summary cho hội thoại dài.
*/

/* -------------------------------------------------------------------------- */
/* 1. CHAT CONVERSATION                                                       */
/* -------------------------------------------------------------------------- */
IF OBJECT_ID(N'dbo.ChatConversation', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.ChatConversation
    (
        ConversationId UNIQUEIDENTIFIER NOT NULL,
        TenantId NVARCHAR(200) NOT NULL,
        UserId NVARCHAR(200) NOT NULL,
        Title NVARCHAR(300) NULL,

        -- Rolling summary của các turn cũ.
        Summary NVARCHAR(MAX) NULL,

        -- Summary đã bao phủ đến TurnNo nào.
        SummaryUpToTurn INT NOT NULL
            CONSTRAINT DF_ChatConversation_SummaryUpToTurn DEFAULT (0),

        -- Số thứ tự sẽ cấp cho turn tiếp theo.
        -- Dùng UPDATE ... OUTPUT để tăng atomically, không dùng MAX(TurnNo)+1.
        NextTurnNo INT NOT NULL
            CONSTRAINT DF_ChatConversation_NextTurnNo DEFAULT (1),

        CreatedAt DATETIME2(7) NOT NULL
            CONSTRAINT DF_ChatConversation_CreatedAt DEFAULT SYSUTCDATETIME(),

        UpdatedAt DATETIME2(7) NOT NULL
            CONSTRAINT DF_ChatConversation_UpdatedAt DEFAULT SYSUTCDATETIME(),

        -- SQL Server tự cập nhật mỗi lần row thay đổi.
        RowVersion ROWVERSION NOT NULL,

        CONSTRAINT PK_ChatConversation PRIMARY KEY (ConversationId),
        CONSTRAINT CK_ChatConversation_SummaryUpToTurn CHECK (SummaryUpToTurn >= 0),
        CONSTRAINT CK_ChatConversation_NextTurnNo CHECK (NextTurnNo >= 1)
    );
END;
GO

IF NOT EXISTS
(
    SELECT 1
    FROM sys.indexes
    WHERE name = N'IX_ChatConversation_Tenant_User_Updated'
      AND object_id = OBJECT_ID(N'dbo.ChatConversation')
)
BEGIN
    CREATE INDEX IX_ChatConversation_Tenant_User_Updated
    ON dbo.ChatConversation (TenantId, UserId, UpdatedAt DESC);
END;
GO

/* -------------------------------------------------------------------------- */
/* 2. CHAT TURN                                                               */
/* -------------------------------------------------------------------------- */
IF OBJECT_ID(N'dbo.ChatTurn', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.ChatTurn
    (
        TurnId UNIQUEIDENTIFIER NOT NULL,
        ConversationId UNIQUEIDENTIFIER NOT NULL,

        -- UUID từ frontend. Cùng RequestId phải được replay thay vì chạy lại.
        RequestId UNIQUEIDENTIFIER NOT NULL,

        TurnNo INT NOT NULL,

        -- Câu user nhập nguyên bản.
        OriginalQuestion NVARCHAR(4000) NOT NULL,

        -- Câu đã resolve theo context, ví dụ:
        -- "Nó ở đâu?" -> "Robot AGV-01 hiện đang ở đâu?"
        StandaloneQuestion NVARCHAR(4000) NULL,

        -- auto/documents/sql/hybrid mà caller yêu cầu.
        Mode VARCHAR(20) NOT NULL,

        -- Route cuối cùng của QuestionAnsweringService.
        Route VARCHAR(20) NULL,

        -- Query key đã được dùng nếu có.
        QueryKey NVARCHAR(200) NULL,

        -- Có thể lưu parameters an toàn nếu service trả được chúng.
        ParametersJson NVARCHAR(MAX) NULL,

        -- Trạng thái turn.
        Status VARCHAR(20) NOT NULL,

        -- Mã lỗi an toàn, không lưu raw stack trace cho user-facing record.
        ErrorCode VARCHAR(100) NULL,

        -- Response JSON hoàn chỉnh để replay idempotent.
        ResponseJson NVARCHAR(MAX) NULL,

        StartedAt DATETIME2(7) NOT NULL
            CONSTRAINT DF_ChatTurn_StartedAt DEFAULT SYSUTCDATETIME(),

        CompletedAt DATETIME2(7) NULL,

        CONSTRAINT PK_ChatTurn PRIMARY KEY (TurnId),

        CONSTRAINT FK_ChatTurn_Conversation
            FOREIGN KEY (ConversationId)
            REFERENCES dbo.ChatConversation(ConversationId),

        CONSTRAINT UQ_ChatTurn_RequestId UNIQUE (RequestId),
        CONSTRAINT UQ_ChatTurn_Conversation_TurnNo UNIQUE (ConversationId, TurnNo),

        CONSTRAINT CK_ChatTurn_TurnNo CHECK (TurnNo >= 1),

        CONSTRAINT CK_ChatTurn_Mode CHECK
        (
            Mode IN ('auto', 'documents', 'sql', 'hybrid')
        ),

        CONSTRAINT CK_ChatTurn_Status CHECK
        (
            Status IN ('processing', 'completed', 'failed')
        ),

        CONSTRAINT CK_ChatTurn_Route CHECK
        (
            Route IS NULL
            OR Route IN ('documents', 'sql', 'hybrid')
        ),

        CONSTRAINT CK_ChatTurn_ParametersJson CHECK
        (
            ParametersJson IS NULL OR ISJSON(ParametersJson) = 1
        ),

        CONSTRAINT CK_ChatTurn_ResponseJson CHECK
        (
            ResponseJson IS NULL OR ISJSON(ResponseJson) = 1
        )
    );
END;
GO

-- Chỉ cho phép MỘT turn processing trong mỗi conversation.
-- Đây là lớp bảo vệ ở database, áp dụng cả khi FastAPI chạy nhiều worker/process.
IF NOT EXISTS
(
    SELECT 1
    FROM sys.indexes
    WHERE name = N'UX_ChatTurn_OneProcessingPerConversation'
      AND object_id = OBJECT_ID(N'dbo.ChatTurn')
)
BEGIN
    CREATE UNIQUE INDEX UX_ChatTurn_OneProcessingPerConversation
    ON dbo.ChatTurn (ConversationId)
    WHERE Status = 'processing';
END;
GO

IF NOT EXISTS
(
    SELECT 1
    FROM sys.indexes
    WHERE name = N'IX_ChatTurn_Conversation_Recent'
      AND object_id = OBJECT_ID(N'dbo.ChatTurn')
)
BEGIN
    CREATE INDEX IX_ChatTurn_Conversation_Recent
    ON dbo.ChatTurn (ConversationId, TurnNo DESC)
    INCLUDE (Status, StandaloneQuestion, Route, QueryKey, StartedAt, CompletedAt);
END;
GO

/* -------------------------------------------------------------------------- */
/* 3. CHAT MESSAGE                                                            */
/* -------------------------------------------------------------------------- */
IF OBJECT_ID(N'dbo.ChatMessage', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.ChatMessage
    (
        MessageId UNIQUEIDENTIFIER NOT NULL,
        ConversationId UNIQUEIDENTIFIER NOT NULL,
        TurnId UNIQUEIDENTIFIER NOT NULL,
        TurnNo INT NOT NULL,

        -- Chỉ lưu user/assistant trong lịch sử hiển thị.
        Role VARCHAR(20) NOT NULL,

        Content NVARCHAR(MAX) NOT NULL,

        CreatedAt DATETIME2(7) NOT NULL
            CONSTRAINT DF_ChatMessage_CreatedAt DEFAULT SYSUTCDATETIME(),

        CONSTRAINT PK_ChatMessage PRIMARY KEY (MessageId),

        CONSTRAINT FK_ChatMessage_Conversation
            FOREIGN KEY (ConversationId)
            REFERENCES dbo.ChatConversation(ConversationId),

        CONSTRAINT FK_ChatMessage_Turn
            FOREIGN KEY (TurnId)
            REFERENCES dbo.ChatTurn(TurnId),

        -- Mỗi turn chỉ có tối đa một user message và một assistant message.
        CONSTRAINT UQ_ChatMessage_Turn_Role UNIQUE (TurnId, Role),

        CONSTRAINT CK_ChatMessage_TurnNo CHECK (TurnNo >= 1),
        CONSTRAINT CK_ChatMessage_Role CHECK (Role IN ('user', 'assistant'))
    );
END;
GO

IF NOT EXISTS
(
    SELECT 1
    FROM sys.indexes
    WHERE name = N'IX_ChatMessage_Conversation_Recent'
      AND object_id = OBJECT_ID(N'dbo.ChatMessage')
)
BEGIN
    CREATE INDEX IX_ChatMessage_Conversation_Recent
    ON dbo.ChatMessage (ConversationId, TurnNo DESC, CreatedAt DESC)
    INCLUDE (Role);
END;
GO
```

# Cấu trúc chat
Ta có cấu trúc đoạn chat như sau.  
```bash
FastAPI
   │
   ▼
ConversationService
   │
   ├── SQL Server: lưu hội thoại
   │
   ├── lấy summary
   │
   ├── lấy 6-10 message gần nhất
   │
   └── QuestionContextResolver
               │
               │ "Nó đang ở đâu?"
               ▼
       "Robot AGV-01 hiện đang ở đâu?"
               │
               ▼
       QuestionIntentRouter
               │
        ┌──────┼──────┐
        ▼      ▼      ▼
    documents  sql   hybrid
        │      │      │
        └──────┴──────┘
               │
               ▼
     QuestionAnsweringService
               │
               ▼
        lưu answer vào SQL
```

# Ví dụ multi-turn

Turn 1

User:

Robot AGV-01 hiện đang ở trạng thái nào?

SQL Server lưu:

ChatTurn.OriginalQuestion = Robot AGV-01 hiện đang ở trạng thái nào?
ChatTurn.Status = processing

Resolver thấy chưa có history nên giữ nguyên câu hỏi.

Router có thể trả:

{
  "route": "sql",
  "query_key": "get_robot_status",
  "parameters": {"robot_id": "AGV-01"},
  "confidence": 0.95
}

Khi pipeline trả lời xong, turn được cập nhật:

Status = completed
StandaloneQuestion = Robot AGV-01 hiện đang ở trạng thái nào?
ResponseJson = {...QuestionResponse đầy đủ...}

Turn 2

User:

Nó đang ở đâu?

ConversationRepository.load_context() lấy Turn 1.

QuestionContextResolver nhận:

RECENT_MESSAGES:
USER: Robot AGV-01 hiện đang ở trạng thái nào?
ASSISTANT: ...

CURRENT_QUESTION:
Nó đang ở đâu?

Resolver trả:

Robot AGV-01 hiện đang ở đâu?

Chỉ câu đã resolve này mới được đưa vào QuestionIntentRouter và retrieval/SQL.

3. Tại sao cần RequestId?

Giả sử server xử lý xong nhưng response bị mất do mạng:

Frontend -> POST request_id=A
Server   -> xử lý xong + save DB
Network  -> timeout
Frontend -> retry request_id=A

Nếu không có idempotency, chatbot tạo hai turn giống nhau.

Trong bundle:

ChatTurn.RequestId có UNIQUE constraint.

ResponseJson lưu response đã hoàn thành.

retry cùng request_id sẽ replay response cũ.

không gọi Ollama/Qdrant/SQL lần hai.

Nếu user thực sự muốn hỏi lại câu cũ, frontend phải tạo request_id mới.

4. Tại sao chỉ cho một processing turn / conversation?

Ví dụ frontend gửi rất nhanh:

Turn A: Robot AGV-01 đang lỗi gì?
Turn B: Nó đang ở đâu?

Nếu A và B chạy đồng thời, B có thể load history trước khi A hoàn tất và không biết nó là AGV-01.

SQL Server có filtered unique index:

CREATE UNIQUE INDEX UX_ChatTurn_OneProcessingPerConversation
ON dbo.ChatTurn (ConversationId)
WHERE Status = 'processing';

Vì vậy:

Conversation A chỉ chạy một turn một lúc.

Conversation B/C vẫn chạy đồng thời bình thường.

Nếu process crash và để turn processing, request mới sẽ cleanup turn quá cũ theo chat_stale_processing_seconds.

Giá trị này phải lớn hơn timeout tổng của QuestionAnsweringService.

5. Rolling summary

Không gửi toàn bộ 100 turn vào Llama.

Ví dụ:

Summary: Turn 1 -> 20
Recent:  Turn 21 -> 28
Current: Turn 29

Khi số turn chưa summary vượt ngưỡng, ConversationSummarizer nén các turn cũ hơn và vẫn giữ chat_keep_recent_turns nguyên văn.

Summary update dùng optimistic condition trên SummaryUpToTurn, vì vậy hai worker cùng summarize sẽ không ghi đè summary mới hơn.

6. Các lỗi router đã sửa

Trace concurrent

Không dùng singleton mutable:

self.last_llama_trace = trace

Mà dùng ContextVar, mỗi asyncio request/task thấy trace riêng.

KeyError registry

_require_registered_query() giữ nguyên KeyError khi key không tồn tại, chỉ đổi các lỗi registry thực sự thành RuntimeError.

Confidence

Sai:

confidence = 200 -> clamp -> 1.0

Mới:

confidence ngoài [0,1] -> 0.0

Parameter allowlist

Nếu registry có metadata parameter, router không được gửi parameter ngoài danh sách đó.

7. Resource lifecycle

app_container.py tạo một lần cho mỗi FastAPI process:

Database engine
OllamaClient
QdrantRepository
SafeSqlServerService
Retriever
Reranker
IntentRouter
ContextBuilder
AnswerGenerator
QuestionAnsweringService
ConversationRepository
QuestionContextResolver
ConversationSummarizer
ChatService

Nhưng ConversationRepository KHÔNG giữ AsyncSession singleton. Mỗi operation dùng:

async with session_factory() as session:
    ...

8. Các import cần kiểm tra trong project thật

Bundle giả định file hiện tại của bạn nằm tại:

from services.question_answering_service import QuestionAnsweringService

Nếu file của bạn tên/path khác, sửa hai file:

app_container.py

main.py

Ngoài ra api/chat_schemas.py và conversation/service.py dùng schema hiện có:

from schemas import QuestionMode, QuestionRequest, QuestionResponse

9. Test nhanh

Chạy SQL script trước.

Sau đó:

pip install -r requirements_additions.txt
uvicorn main:app --host 0.0.0.0 --port 8000

Terminal khác:

python example_client.py

Kiểm tra SQL Server:

SELECT * FROM dbo.ChatConversation ORDER BY CreatedAt DESC;
SELECT * FROM dbo.ChatTurn ORDER BY StartedAt DESC;
SELECT * FROM dbo.ChatMessage ORDER BY CreatedAt DESC;

Bạn nên thấy:

Turn 1 OriginalQuestion    = Robot AGV-01 hiện đang ở trạng thái nào?
Turn 2 OriginalQuestion    = Nó đang ở đâu?
Turn 2 StandaloneQuestion  = Robot AGV-01 hiện đang ở đâu?

10. Giai đoạn tiếp theo sau khi bản này chạy ổn

Sau khi conversation SQL chạy ổn, bước tiếp theo hợp lý là thêm semantic conversation memory vào Qdrant để tìm lại các turn rất cũ không còn nằm trong recent messages/summary. Không nên làm bước đó trước khi idempotency, per-conversation ordering và SQL history đã ổn định.


# Sửa lỗi
## 1. Khi 1 chat turn bị lỗi
Khi 1 chat turn bị lỗi, nó chưa được hoàn tất (đang trong trạng thái `processing`) thì hiện tại bạn không thể đặt câu hỏi mới cho đoạn hội thoại đó. Tất nhiên hệ thống vẫn có thể tự động xử lý là sau một khoảng thời gian đủ lâu, nếu đoạn chat đó chưa xử lý xong thì hệ thống tự động hủy đoạn chat đó để người dùng có thể đặt câu hỏi mới. Tuy nhiên thường chúng ta cần phải xử lý gấp, vì vậy có thể sửa thủ công trên Database như sau:  
Chỉ cần thay thế `TurnID` tương ứng với để cập nhật cho đoạn chat đó.  

Để xác định `TurnID` ta cần biết ID của cuộc hội thoại đó. Sau đó nhập ID của cuộc thội thoại bên dưới  
```SQL
DECLARE @ConversationId UNIQUEIDENTIFIER =
    'CONVERSATION-ID';


SELECT
    TurnId,
    RequestId,
    TurnNo,
    OriginalQuestion,
    StandaloneQuestion,
    Mode,
    Route,
    QueryKey,
    Status,
    ErrorCode,
    StartedAt,
    CompletedAt
FROM dbo.ChatTurn
WHERE ConversationId = @ConversationId
ORDER BY TurnNo ASC;
```
Khi đó CSDL sẽ trả ra toàn bộ hội thoại của đoạn chat đó như sau:  
```bash
TurnID             TurnNo  Status       Question
---------------------------------------------------
123asbd5as         1       completed    Robot AGV-01 đang ở đâu?
akfnr425qf         2       completed    Nó đang thực hiện nhiệm vụ gì?
le5ehr22           3       processing   Nếu robot lỗi thì làm thế nào?
```
Trong trường hợp này ta nhận thấy `Turn 3` đang có trạng thái là `processing`. Vì vậy đoạn hội thoại này đang bị treo, không thể tạo mới câu hỏi khi câu hỏi cũ chưa kết thúc.  
Ta lấy `TurnID` của Turn 3 và cập nhật lại trạng thái của đoạn này là `failed` để có thể người dùng đặt lại câu hỏi.  
```SQL
SET XACT_ABORT ON;

-- Turn ID cần cập nhật trạng thái
DECLARE @TurnId UNIQUEIDENTIFIER =
    'le5ehr22';

BEGIN TRY
    BEGIN TRANSACTION;
    -- ========================================================
    -- KIỂM TRA TRƯỚC KHI SỬA
    -- ========================================================
    SELECT
        TurnId,
        ConversationId,
        TurnNo,
        Status,
        ErrorCode,
        OriginalQuestion,
        StartedAt,
        CompletedAt
    FROM dbo.ChatTurn
    WHERE TurnId = @TurnId;

    -- ========================================================
    -- HỦY TURN
    -- ========================================================
    UPDATE dbo.ChatTurn
    SET
        Status = 'failed',
        ErrorCode = 'MANUAL_CANCELLED',
        CompletedAt = SYSUTCDATETIME()
    WHERE
        TurnId = @TurnId
        AND Status = 'processing';

    -- ========================================================
    -- KIỂM TRA CÓ UPDATE THẬT KHÔNG
    -- ========================================================
    IF @@ROWCOUNT = 0
    BEGIN

        -- Không có row nào được update.
        --
        -- Có thể:
        -- - TurnId sai;
        -- - turn đã failed;
        -- - turn đã completed.
        THROW 50001,
            'ChatTurn không tồn tại hoặc không còn ở trạng thái processing.',
            1;
    END;

    -- ========================================================
    --  XEM KẾT QUẢ
    -- ========================================================
    SELECT
        TurnId,
        ConversationId,
        TurnNo,
        Status,
        ErrorCode,
        StartedAt,
        CompletedAt
    FROM dbo.ChatTurn
    WHERE TurnId = @TurnId;

    -- Mọi thứ đúng -> lưu thay đổi.
    COMMIT TRANSACTION;

END TRY

BEGIN CATCH
    -- Nếu có bất kỳ lỗi nào thì rollback.
    IF @@TRANCOUNT > 0
        ROLLBACK TRANSACTION;
    -- Ném lại lỗi để SSMS hiển thị.
    THROW;

END CATCH;
```
### 1.1 Tạo procedure sửa turn bị lỗi
Thay vì sử dụng câu lệnh truy vấn `UPDATE` mỗi lần có turn bị lỗi, ta tạo `store procedure`  
```SQL
CREATE OR ALTER PROCEDURE dbo.usp_AdminCancelChatTurn
    -- Turn cần hủy.
    @TurnId UNIQUEIDENTIFIER,
    -- Mã lỗi muốn ghi.
    @ErrorCode VARCHAR(100) = 'MANUAL_CANCELLED'

AS
BEGIN
    SET NOCOUNT ON;
    -- Nếu có runtime error,
    -- SQL Server sẽ rollback transaction.
    SET XACT_ABORT ON;
    BEGIN TRY
        BEGIN TRANSACTION;

        -- ====================================================
        -- KIỂM TRA TURN CÓ TỒN TẠI KHÔNG
        -- ====================================================
        IF NOT EXISTS
        (
            SELECT 1
            FROM dbo.ChatTurn
            WHERE TurnId = @TurnId
        )
        BEGIN
            THROW 50001,
                'Không tìm thấy ChatTurn.',
                1;

        END;


        -- ====================================================
        -- CHỈ HỦY TURN PROCESSING
        -- ====================================================
        UPDATE dbo.ChatTurn
        SET
            Status = 'failed',
            ErrorCode = @ErrorCode,
            CompletedAt = SYSUTCDATETIME(),
            -- Response đang xử lý dở không nên replay.
            ResponseJson = NULL

        WHERE
            TurnId = @TurnId
            AND Status = 'processing';

        -- ====================================================
        -- KHÔNG UPDATE ĐƯỢC
        -- ====================================================
        IF @@ROWCOUNT = 0
        BEGIN
            THROW 50002,
                'ChatTurn không còn ở trạng thái processing.',
                1;
        END;

        COMMIT TRANSACTION;

        -- ====================================================
        -- TRẢ KẾT QUẢ
        -- ====================================================
        SELECT
            TurnId,
            ConversationId,
            TurnNo,
            OriginalQuestion,
            Status,
            ErrorCode,
            StartedAt,
            CompletedAt

        FROM dbo.ChatTurn
        WHERE TurnId = @TurnId;

    END TRY

    BEGIN CATCH
        IF @@TRANCOUNT > 0
            ROLLBACK TRANSACTION;

        THROW;
    END CATCH;
END;
GO
```
Sau đó ta có thể sử dụng đơn giản như sau:  
```SQL
EXEC dbo.usp_AdminCancelChatTurn
    @TurnId = '5F7E765A-6731-4B39-9D70-5DB59BE86661',
    @ErrorCode = 'MANUAL_CANCELLED';
```
## 2. Các đoạn chat bị treo
Ta có thể hủy các lệnh bị treo quá `10 phút` trên mọi hội thoại như sau:  
Đầu tiên ta cần xác nhận các lệnh đang có trạng thái là `processing` trước khi thực hiện các lệnh `update`.  
```SQL
SELECT
    TurnId,
    ConversationId,
    TurnNo,
    OriginalQuestion,
    Status,
    StartedAt,

    DATEDIFF(
        SECOND,
        StartedAt,
        SYSUTCDATETIME()
    ) AS ProcessingSeconds

FROM dbo.ChatTurn

WHERE
    Status = 'processing'

ORDER BY StartedAt ASC;
```
Sau đó ta có thể hủy các lệnh đã treo quá 10 phút.  
```SQL
-- ============================================================
-- HỦY TẤT CẢ TURN PROCESSING QUÁ 10 PHÚT
-- ============================================================

UPDATE dbo.ChatTurn
SET
    Status = 'failed',
    ErrorCode = 'STALE_PROCESSING_TURN',
    CompletedAt = SYSUTCDATETIME()

WHERE
    Status = 'processing'
    -- Chỉ xử lý những turn thực sự đã quá lâu.
    AND StartedAt <
        DATEADD(
            MINUTE,
            -10,
            SYSUTCDATETIME()
        );
```

## 3. Turn đã trả lời thành công nhưng chưa kịp cập nhật
Có thể khi người dùng hỏi câu hỏi, chatbot đã trả lời câu hỏi nhưng hệ thống xảy ra lỗi trước khi cập nhật dữ liệu  
```bash
Llama trả lời thành công
      ↓
ChatMessage assistant đã INSERT
      ↓
server lỗi trước UPDATE ChatTurn
```
Chỉ sử dụng cách này khi chắc chắn đã có câu trả lời từ chatbot và dữ liệu của turn thực sự hoàn chỉnh.
Nếu không chắc chắn, an toàn hơn là đưa nó về trạng thái `failed` để dữ liệu hội thoại không sử dụng những câu này, vì hội thoại chỉ lấy dữ liệu từ những turn có trạng thái là `completed`.  
Đầu tiên ta cần kiểm tra lượt chat đó.  
```SQL
DECLARE @TurnId UNIQUEIDENTIFIER =
    'YOUR-TURN-ID';


SELECT
    T.TurnId,
    T.TurnNo,
    T.Status,
    T.ResponseJson,
    M.Role,
    M.Content
FROM dbo.ChatTurn AS T

LEFT JOIN dbo.ChatMessage AS M
    ON M.TurnId = T.TurnId

WHERE T.TurnId = @TurnId;
```
Nếu ta nhận thấy dữ liệu:  
```bash
Status     processing

Role       user
Content    ...

Role       assistant
Content    Câu trả lời đầy đủ...
```
thì ta có thể nói răng câu trả lời thực sự đã có, thì ta cập nhật lại turn đó  
```SQL
UPDATE dbo.ChatTurn
SET
    Status = 'completed',
    ErrorCode = NULL,
    CompletedAt = SYSUTCDATETIME()

WHERE
    TurnId = @TurnId
    AND Status = 'processing';
```
## 4. Lượt chat bị nhầm trạng thái complete
Khi đoạn chat có trạng thái là `completed` là hoàn thành nhưng thực tế câu trả lời từ chatbot bị lỗi:  
```bash
"Ollama internal error..."
```
hoặc dữ liệu bị hỏng. Thì ta nên vô hiệu hóa lượt chat này.  
```SQL
DECLARE @TurnId UNIQUEIDENTIFIER =
    'YOUR-TURN-ID';

UPDATE dbo.ChatTurn
SET
    Status = 'failed',
    ErrorCode = 'INVALID_COMPLETED_RESPONSE',
    ResponseJson = NULL,
    CompletedAt = SYSUTCDATETIME()

WHERE TurnId = @TurnId;
```
Khi đó các turn bị lỗi sẽ không được sử dụng nữa, nó sẽ không ảnh hưởng đến các nội dung của toàn bộ đoạn hội thoại, vì ta chỉ sử dụng dữ liệu của các đoạn chat có trạng thái là `completed`.  
## 5. Khi câu trả lời từ chatbot lỗi
Khi người dùng đặt câu hỏi nhưng chat không thể trả lời, hoặc trả lời sai, ta không muốn sử dụng dữ liệu này.  
```bash
USER:
Robot AGV-01 đang ở đâu?

ASSISTANT:
<response hỏng>
```
### 5.1 Chuyển đổi sang trạng thái fail
Lúc đó ta muốn giữ câu hỏi của người dùng để xác thực và debug, chỉ nên xóa câu trả lời hỏng từ chatbot.  
Ta xóa câu trả lời chatbot vì dữ liệu này hỏng, ta không sử dụng nó, và chỉ cần cập nhật trạng thái là `Failed` cho câu hỏi người dùng  
```SQL
DECLARE @TurnId UNIQUEIDENTIFIER =
    'YOUR-TURN-ID';

BEGIN TRANSACTION;
-- ------------------------------------------------------------
-- XÓA CHỈ MESSAGE CỦA ASSISTANT
-- ------------------------------------------------------------
DELETE FROM dbo.ChatMessage
WHERE
    TurnId = @TurnId
    AND Role = 'assistant';

-- ------------------------------------------------------------
-- CHUYỂN TURN THÀNH FAILED
-- ------------------------------------------------------------
UPDATE dbo.ChatTurn
SET
    Status = 'failed',
    ErrorCode = 'ASSISTANT_RESPONSE_REMOVED',
    ResponseJson = NULL,
    CompletedAt = SYSUTCDATETIME()
WHERE TurnId = @TurnId;


-- ------------------------------------------------------------
-- KIỂM TRA
-- ------------------------------------------------------------
SELECT *
FROM dbo.ChatMessage
WHERE TurnId = @TurnId;

SELECT *
FROM dbo.ChatTurn
WHERE TurnId = @TurnId;


COMMIT TRANSACTION;
```
### 5.2 Xóa dữ liệu một turn lỗi
Thông thường không cần phải xóa một turn bị lỗi, ta chỉ cần cập nhật trạng thái `failed` cho nó thì sẽ dễ dàng truy xuất hoặc debug. Nhưng nếu dữ liệu test bị hỏng và ta muốn xóa sạch, cần nhớ liên kết giữa hai bảng:  
```bash
ChatTurn
   ▲
   │ Foreign Key
ChatMessage
```
Vì `ChatMessage.TurnId` tham chiếu tới `ChatTurn.TurnId`, ta phải xóa `child ChatMessage` trước rồi mới xóa `parent ChatTurn`; đây là quy tắc của foreign key khi không cấu hình cascade delete.  
```SQL
DECLARE @TurnId UNIQUEIDENTIFIER =
    'YOUR-TURN-ID';

SET XACT_ABORT ON;

BEGIN TRY
    BEGIN TRANSACTION;
    -- ========================================================
    -- KIỂM TRA DỮ LIỆU SẮP XÓA
    -- ========================================================
    SELECT *
    FROM dbo.ChatTurn
    WHERE TurnId = @TurnId;

    SELECT *
    FROM dbo.ChatMessage
    WHERE TurnId = @TurnId;

    -- ========================================================
    -- XÓA CHILD TRƯỚC
    -- ========================================================
    DELETE FROM dbo.ChatMessage
    WHERE TurnId = @TurnId;

    -- ========================================================
    -- XÓA PARENT
    -- ========================================================
    DELETE FROM dbo.ChatTurn
    WHERE TurnId = @TurnId;

    -- Commit dữ liệu nếu không có lỗi gì
    COMMIT TRANSACTION;

END TRY

BEGIN CATCH
    IF @@TRANCOUNT > 0
        ROLLBACK TRANSACTION;

    THROW;
END CATCH;
```
Và không cần phải xóa `NextToTurn`. Ví dụ:  
```bash
Turn 1
Turn 2
Turn 3  ← bị xóa
Turn 4
```
Không nên cố biến `Turn 4` thành `Turn 3` vì có thể ảnh hưởng tới:  
```bash
summary
message
logging
audit
request replay
```
## 6. Cuộc hội thoại gặp lỗi
Ví dụ một conversation test bị hỏng hoàn toàn.  
Quan hệ hiện tại giữa các bảng như sau:  
```bash
ChatConversation
       │
       ├──── ChatTurn
       │
       └──── ChatMessage
```
Do `foreign key`, phải xóa các `chil` trước rồi sau đó mới xóa `parent`.  

```SQL
DECLARE @ConversationId UNIQUEIDENTIFIER =
    'YOUR-CONVERSATION-ID';

SET XACT_ABORT ON;
BEGIN TRY
    BEGIN TRANSACTION;

    -- ========================================================
    -- KIỂM TRA
    -- ========================================================
    SELECT *
    FROM dbo.ChatConversation
    WHERE ConversationId = @ConversationId;

    SELECT *
    FROM dbo.ChatTurn
    WHERE ConversationId = @ConversationId
    ORDER BY TurnNo;

    SELECT *
    FROM dbo.ChatMessage
    WHERE ConversationId = @ConversationId
    ORDER BY TurnNo;

    -- ========================================================
    -- XÓA MESSAGE
    -- ========================================================
    DELETE FROM dbo.ChatMessage
    WHERE ConversationId = @ConversationId;

    -- ========================================================
    -- XÓA TURN
    -- ========================================================
    DELETE FROM dbo.ChatTurn
    WHERE ConversationId = @ConversationId;

    -- ========================================================
    -- XÓA CONVERSATION
    -- ========================================================
    DELETE FROM dbo.ChatConversation
    WHERE ConversationId = @ConversationId;

    -- Commit dữ liệu
    COMMIT TRANSACTION;
END TRY

BEGIN CATCH
    IF @@TRANCOUNT > 0
        ROLLBACK TRANSACTION;

    THROW;
END CATCH;
```
## 7. Summary hội thoại không chính xác
### 7.1 AI tổng kết nội dung hội thoại không chính xác
Khi AI tổng hợp nội dung cuộc hội thoại cũ, có thể tổng hợp dữ liệu sai như sau:  
```bash
Summary:
Robot đang theo dõi là AGV-02
```
Nhưng thực tế người dùng đang nói về `AGV-01`, vì vậy dữ liệu này đã được tổng hợp sai, nếu để nguyên thì AI sẽ tiếp tục hiểu sai toàn bộ nội dung đoạn hội thoại.  
Ta chỉ cần đưa giá trị `Summary` về `NULL` là được, khi người dùng đặt câu hỏi mới thì AI tự động summary lại cuộc hội thoại này.  
```SQL
DECLARE @ConversationId UNIQUEIDENTIFIER =
    'YOUR-CONVERSATION-ID';

UPDATE dbo.ChatConversation
SET
    Summary = NULL,
    SummaryUpToTurn = 0,
    UpdatedAt = SYSUTCDATETIME()

WHERE ConversationId = @ConversationId;
```
### 7.2 Người dùng xóa bỏ một đoạn chat complete
Khi tổng hợp nội dung cuộc hội thoại, ta chỉ sử dụng những `chatturn` có trạng thái là `Completed`, tuy nhiên vì lý do nào đó người dùng đã xóa 1 chatturn có trạng thái completed.  
```bash
Summary đã tổng hợp nội dung từ Turn 1 → 20
Hệ thống xóa Turn 10
```
Vì vậy `Summary` hiện tại vẫn chứa nội dung của `turn 10`. Vì vậy nếu đã xóa 1 turn có trạng thái `Completed` thì ta cần reset lại nội dung `Summary` để AI có thể tổng hợp lại nội dung cuộc trò chuyện tốt hơn.  
```SQL
DECLARE @ConversationId UNIQUEIDENTIFIER =
    'YOUR-CONVERSATION-ID';

UPDATE dbo.ChatConversation
SET
    Summary = NULL,
    SummaryUpToTurn = 0,
    UpdatedAt = SYSUTCDATETIME()
WHERE ConversationId = @ConversationId;
```

## 8. Xóa lịch sử hội thoại
Mỗi hội thoại sẽ có một `ConversationId` riêng. Nếu ta muốn giữ ID này, chỉ xóa toàn bộ nội dung hội thoại thì làm như sau:  
```SQL
DECLARE @ConversationId UNIQUEIDENTIFIER =
    'YOUR-CONVERSATION-ID';

SET XACT_ABORT ON;

BEGIN TRY
    BEGIN TRANSACTION;

    -- Xóa tất cả message.
    DELETE FROM dbo.ChatMessage
    WHERE ConversationId = @ConversationId;

    -- Xóa tất cả turn.
    DELETE FROM dbo.ChatTurn
    WHERE ConversationId = @ConversationId;

    -- Reset conversation.
    UPDATE dbo.ChatConversation
    SET
        Summary = NULL,
        SummaryUpToTurn = 0,
        -- Vì chúng ta thực sự reset toàn bộ history nên mới reset về 1.
        NextTurnNo = 1,
        UpdatedAt = SYSUTCDATETIME()

    WHERE ConversationId = @ConversationId;

    COMMIT TRANSACTION;

END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0
        ROLLBACK TRANSACTION;

    THROW;
END CATCH;
```
Chúng ta chỉ reset `NextTurnNo = 1` trong trường hợp đã xóa toàn bộ `ChatTurn` của `conversation`.  
## 9. Kiểm tra toàn bộ hội thoại đang bị khóa
Ta cần kiểm tra các cuộc hội thoại nào đang được sử dụng, và xem nó có bị treo hay không  
```SQL
SELECT
    C.ConversationId,
    C.TenantId,
    C.UserId,
    C.Title,
    T.TurnId,
    T.TurnNo,
    T.RequestId,
    T.OriginalQuestion,
    T.Status,
    T.ErrorCode,
    T.StartedAt,

    DATEDIFF(SECOND, T.StartedAt, SYSUTCDATETIME()) AS ProcessingSeconds

FROM dbo.ChatTurn AS T

INNER JOIN dbo.ChatConversation AS C
    ON C.ConversationId = T.ConversationId

WHERE
    T.Status = 'processing'
ORDER BY
    T.StartedAt ASC;
``` 
Khi đó ta có thể nhận được kết quả như sau:  
```bash
Conversation       Turn    ProcessingSeconds
------------------------------------------------
C1                 12      25
C2                 8       935
C3                 3       42
```
Ta có thể đọc dữ liệu như sau:  
```bash
C1 = 25 giây
→ có thể đang chạy bình thường

C3 = 42 giây
→ có thể bình thường

C2 = 935 giây
→ hơn 15 phút → rất có thể bị treo
```
Sau đó ta có thể hủy toàn bộ turn đang bị treo quá 10 phút.  
## 10. Các mã lỗi
```bash
MANUAL_CANCELLED
STALE_PROCESSING_TURN
OLLAMA_TIMEOUT
OLLAMA_UNAVAILABLE
QDRANT_TIMEOUT
QDRANT_UNAVAILABLE
SQL_TIMEOUT
SQL_EXECUTION_FAILED
ROUTER_FAILED
CONTEXT_RESOLVE_FAILED
GENERATION_FAILED
PIPELINE_TIMEOUT
PIPELINE_FAILED
INVALID_RESPONSE
SERVER_SHUTDOWN
```
## 11. Kiểm tra dữ liệu đầy đủ của 1 turn
aaa
```SQL
DECLARE @TurnId UNIQUEIDENTIFIER =
    'YOUR-TURN-ID';

-- ============================================================
-- THÔNG TIN TURN
-- ============================================================

SELECT
    T.TurnId,
    T.ConversationId,
    T.RequestId,
    T.TurnNo,
    T.OriginalQuestion,
    T.StandaloneQuestion,
    T.Mode,
    T.Route,
    T.QueryKey,
    T.ParametersJson,
    T.Status,
    T.ErrorCode,
    T.ResponseJson,
    T.StartedAt,
    T.CompletedAt,
    DATEDIFF(MILLISECOND, T.StartedAt, COALESCE(T.CompletedAt, SYSUTCDATETIME())) AS DurationMilliseconds

FROM dbo.ChatTurn AS T
WHERE T.TurnId = @TurnId;

-- ============================================================
-- MESSAGE
-- ============================================================
SELECT
    M.MessageId,
    M.TurnNo,
    M.Role,
    M.Content,
    M.CreatedAt

FROM dbo.ChatMessage AS M
WHERE M.TurnId = @TurnId
ORDER BY M.CreatedAt;
```