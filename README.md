# 大學選課系統（資料庫期末專題）

仿台科大選課系統的選課網站，學生可以用**網頁**或**英文自然語言（agent）**選課，兩邊共用同一個 PostgreSQL 資料庫。

- 擋衝堂、18 學分上限、人數上限、分班規則（可選班級＋備註）
- 初選登記志願 → 抽籤 → 加退選、授權碼選課
- 老師查詢修課名單、打成績（agent 改成績前需確認）
- 加選、退選成功寄 Gmail 確認信
- 每頁右下角 AI 小幫手：查課、我能選的課，也能加退選（先預覽，按確認才執行）

只在本機執行，不部署到網路上。

## 技術

| 部分 | 使用 |
|---|---|
| 資料庫 | PostgreSQL（`database/schema.sql`） |
| 後端 | Python、psycopg 3、FastAPI |
| Agent | LangGraph、LangChain、Ollama `llama3.2:3b` |
| 前端 | HTML、Bootstrap 3（選課頁）／ Bootstrap 5（登入頁）、jQuery |

## 資料夾結構

```
finalproj/
├── database/
│   ├── schema.sql            資料庫結構（所有表格、欄位名稱以這份為準）
│   ├── seed.py               重建表格並從 data/*.xlsx 匯入資料、建立測試帳號
│   └── db_connection.py      get_connection()：讀 .env 的 DATABASE_URL
├── data/                     課程資料 cs.xlsx / et.xlsx / tx.xlsx
├── backend/
│   ├── app.py                FastAPI：頁面、登入、REST API（只轉接，規則都在 service）
│   ├── outbox.py             寄出 email_outbox 裡待寄的信（加選確認信）
│   ├── auth_service.py       登入驗證、登入者資料
│   ├── student_service.py    學生功能：加退選、初選志願、抽籤、必修預選、待選清單、選課清單
│   ├── instructor_service.py 老師功能：開課清單、修課名單、打成績、授權碼
│   ├── instructor_web.py     老師登入狀態（存在伺服器記憶體）、成績匯出 Excel
│   ├── instructor_agent_routes.py 老師 agent API（/instructor-agent/...）
│   └── service_contracts.py  共用型別：Principal、Result、錯誤碼、CourseService 介面
├── agent/                    LangGraph agent：student_*（A，查詢、加退選）、instructor_*（B，查詢、打成績）
├── frontend/                 網頁（HTML + jQuery，透過 API 讀寫資料庫）
│   └── static/js/            api.js（呼叫 API 共用）、nav.js（導覽列）、chat.js（學生聊天泡泡）、demo.js（demo 課程表）、instructor.js（老師頁面＋教師助理）
├── tests/                    unittest 測試
└── docs/                     介面文件
```

## 環境設定

### 1. Python 套件

```bash
conda create -n dbd python=3.12      # 或使用既有的環境
conda activate dbd
pip install -r requirements.txt
```

### 2. Ollama（agent 用）

```bash
curl -fsSL https://ollama.com/install.sh | sh
ollama pull llama3.2:3b
ollama serve          # 若尚未在背景執行
```

### 3. PostgreSQL

建立資料庫和帳號（只需做一次）：

```bash
sudo -u postgres psql
```
```sql
CREATE USER course_app WITH PASSWORD '自己設定的密碼';
CREATE DATABASE course_registration OWNER course_app;
\q
```

在專案根目錄建立 `.env`（已列入 `.gitignore`，不會上傳）：

```
DATABASE_URL=postgresql://course_app:自己設定的密碼@localhost:5432/course_registration
SESSION_SECRET=一串隨機字（登入 session 的簽章金鑰）
CURRENT_TERM=1151
```

`SESSION_SECRET` 可以用 `python -c "import secrets; print(secrets.token_hex(32))"` 產生；沒設定的話每次重開伺服器都要重新登入。

測試連線，然後建立表格並匯入資料（`seed.py` 會先執行 `schema.sql`，**舊資料會全部刪除**）：

```bash
python database/db_connection.py      # 顯示 Database connection test passed. 表示連線成功
python database/seed.py
```

測試學生的姓名不含數字（例：`B11502003` 王小明），因為教師 agent 改成績的指令只接受文字姓名。

`seed.py` 也會建立**必修預選**（本系必修中，符合可選班級的只有一班才預選）、**demo 授權碼**（三個系共 9 門課，`DEMO_AUTH_CODES`），以及把 4 班選滿的**填充學生**（demo 人滿，`FULL_SECTIONS`）。

登入頁的測試帳號選單只放 4 位 demo 學生（三個系、一到四年級、甲乙班都有），每位在初選、加退選頁下方有「Demo 課程」表，列出可加選、人滿、衝堂、不符合可選班級的課，授權碼頁有他們用的授權碼：

| demo 學生 | 系・年級・班 | 特別可以 demo |
|---|---|---|
| `B11502003` | 電子一甲 03 | 同一門課多班（物理(上) 010 班人滿、006 班可選） |
| `B11415102` | 資工二乙 02 | 乙班不能選限甲班的資料結構 301 班；授權碼跨系選電子系的課 |
| `B11304012` | 材料三甲 12 | 初選兩門課衝堂，抽籤後志願序在後的未中選 |
| `B11215003` | 資工四甲 03 | 加退選加到 16 學分後，再加 3 學分的課 → 超過 18 學分 |

全部測試帳號（密碼都是 `1234`）：

| 帳號 | 說明 |
|---|---|
| `B11502003`、`B11502005`、`B11502012` | 電子一甲 03、05、12 號（物理實習限學號除 4 餘 3、微積分限單號） |
| `B11402101`、`B11402102` | 電子二乙 01、02 號 |
| `B11302001`、`B11202001` | 電子三甲、電子四甲 |
| `B11515001`、`B11415001`、`B11415102`、`B11215003` | 資工一甲、資工二甲、資工二乙、資工四甲 |
| `B11504001`、`B11404001`、`B11404002`、`B11304012` | 材料一甲、材料二甲 01（單號）、02（雙號）、材料三甲 |
| `teacher1`、`teacher2` … | 老師（依 excel 授課教師出現順序）；登入頁選單放 `teacher2`（資工）、`teacher15`（電子）、`teacher35`（材料），班上都有學生 |

## 執行

```bash
conda activate dbd
uvicorn backend.app:app --reload        # 在專案根目錄執行
```

- 網頁：http://127.0.0.1:8000/ （沒登入會導到登入頁；登入後學生到 `index.html`、老師到 `instructor.html`；舊的 `teacher.html` 會依登入身分導向首頁）
- API 測試頁：http://127.0.0.1:8000/docs （先在同一個瀏覽器登入）

| 頁面 | 檔案 | 說明 |
|---|---|---|
| 登入 | `login.html` | 下方有測試帳號選單 |
| 首頁 | `index.html` | |
| 初選登記選課 | `first_round.html` | 輸入課碼加入待選／登記志願，調整志願序 |
| 加退選課 | `add_drop.html` | 加選、退選；待選清單會標示不能選的原因 |
| 授權碼選課 | `auth_code.html` | 課碼＋授權碼加選；下方列出 demo 授權碼 |
| 選課清單 | `course_list.html` | 已選課程＋初選登記（待抽籤）、總學分、功課表、列印、郵寄 |
| 老師：我的授課 | `instructor.html` | 查看自己的班級、搜尋及分頁名單、確認成績修改、下載 Excel、管理授權碼及使用教師 Agent |

### 切換選課階段（demo）

右上角「目前階段」選單，每位學生各自切換，不影響其他學生：

1. **初選**：登記志願（最多 20 個），只有這個階段可以改志願。
2. **加退選**：切換時依志願序抽籤，每門 90% 中籤，中籤後還要通過衝堂、18 學分等規則（**不檢查人數上限**，學生之間不互相影響）。未中選的課放回待選清單。只能往前切換。
3. **重置我的選課**：刪除這學期的選課紀錄、志願結果改回待分發、用過的授權碼還回去，重新預選必修並回到初選（待選清單和志願保留）。

### API

| 方法 | 路徑 | 功能 |
|---|---|---|
| POST | `/login`、GET `/logout` | 登入、登出（session cookie） |
| GET | `/me` | 登入者資料 |
| GET / PUT | `/phase` | 查詢／切換階段（切到加退選時抽籤） |
| POST | `/phase/reset` | 重置我的選課 |
| GET | `/courses?q=` | 用課碼、中英文課名查課（agent 用，**最多 20 班**，關鍵字不能空白） |
| GET / POST / DELETE | `/wishlist`、`/wishlist/{section_id}` | 待選清單 |
| GET / POST / DELETE | `/choices`、`/choices/{section_id}` | 初選志願；POST `/choices/{section_id}/move` 調整順序 |
| GET / POST / DELETE | `/enrollments`、`/enrollments/{section_id}` | 加選（可帶 `auth_code`）、退選 |
| GET | `/course-table` | 選課清單、總學分、功課表用的節次 |
| POST | `/chat` | AI 小幫手（英文）；學生、老師依登入身分轉給不同 agent |
| POST | `/chat/confirm` | 學生按聊天視窗的「確認 / 取消」，執行 agent 預覽過的加退選 |
| POST | `/instructor-agent/...` | 教師 agent：查詢、成績預覽與確認 |
| GET | `/sections/{section_id}/grades.xlsx` | 教師匯出所授班級的有效修課名單 |
| GET / POST | `/sections/{section_id}/auth-codes` | 教師查詢及發放所授班級的授權碼 |
| POST | `/course-table/email` | 郵寄選課清單給學生本人（用 `gmail/gmail_service.py` 寄出，要先完成 `docs/gmail_integration.md` 的授權） |

### AI 小幫手（聊天泡泡）

學生頁與教師頁右下角的聊天泡泡都使用**英文**（Llama 3.2 3B 用英文比較穩）。要先安裝 [Ollama](https://ollama.com) 並 `ollama pull llama3.2:3b`。

- 學生頁使用 `/chat` 和 `/chat/confirm`。教師頁使用 `/instructor-agent/...`；既有 `/chat` 教師唯讀查詢仍會使用同一個教師 Agent。
- 教師 agent 查名單用**完整課碼**：`Show the students in CS1012701.`（工具 `list_students` 收 `section_code`，用 `instructor_service.find_section_id` 換成 section_id，權限仍由 `list_students` 檢查）。改成績也用完整課碼：`Change 周子涵's grade to 95 in CS1012701.`（`teacher2`；`for 1151` 可省略，省略時用 `CURRENT_TERM`）。指令由正則解析，Llama 抽出的欄位只用來複查：模型回 null 就略過，抽到的值和正則不同才擋下（3B 模型常漏抽課碼、沒寫學期時會自己編）。
- 教師 session 與待確認成績保存在程序記憶體。整合測試請使用單一 Uvicorn worker。
- 所以**伺服器重開，老師就要重新登入**（`--reload` 每次存檔都會重開）；demo 老師頁面時不要同時改程式。學生不受影響。
- 學生 agent 的工具（`agent/student_tools.py`）：`search_courses`（課碼或課名，最多 20 班）、`list_available_courses`（我能選的課，分成可選／額滿／衝堂／超過學分，最多 20 班）、`list_my_courses`（我的選課、總學分）、`get_my_phase`（目前階段）、`request_add_course`、`request_drop_course`（加退選預覽）。
- `list_available_courses` 和加退選預覽的結果直接當回答（`return_direct`），不讓模型轉述：測試時 3B 模型會把額滿的課列成可選、甚至自己編課。
- 登入者由伺服器從 session 帶入工具，LLM 沒辦法指定是哪個學生。
- 問別人學號的問題，由程式直接回固定訊息，不交給 LLM。

**加退選（先預覽，按確認才執行）**

1. 學生輸入 `Add CS3026701`：模型呼叫 `request_add_course`，工具用 `student_service.check_add_course` 把加選**試跑一次**（規則和真的加選完全一樣，最後一定 rollback），回覆預覽（課名、時間、加選後總學分），聊天視窗出現「Confirm add / Cancel」按鈕。不能選的話直接回原因（人滿、衝堂、超過 18 學分…），不會出現按鈕。
2. 按 Confirm：`POST /chat/confirm` → `StudentAgentInterface.confirm` 呼叫真正的 `add_course` / `drop_course`，寄確認信，頁面的選課清單自動重新讀取。
- 預覽存在伺服器記憶體，只能用一次、5 分鐘過期、只有同一位學生能確認；模型碰不到真正的寫入。
- **一次只加退選一門**：訊息裡有兩個以上課碼（`Add CS3008701 and ET4209701`），或模型一次呼叫兩個加退選工具，都不預覽，回覆請學生一門一門送。一次多門要處理部分成功、合計學分，3B 模型也常漏掉其中一門；每門的預覽都會顯示加選後的總學分，按確認時後端再檢查一次 18 學分。
- 課碼、授權碼只採用**學生訊息裡打的**，模型自己填的不算（避免它自己挑一門課）；退選也可以用已選的課名（`Drop data structures`）。
- 模型沒呼叫加退選工具卻想回答（3B 模型會說「已經幫你加選了」）→ 改回固定的使用說明。
- 例句：`What course can I take?`、`What courses am I taking?`、`Is CS1012701 full?`、`Add CS3026701`、`Drop data structures`、`Add ET3502701 with code B5N1R7TE`

### 加選確認信（outbox）

加選（含授權碼加選）、退選成功都會寄確認信到學生本人的 email：

1. 加選／退選的**同一個交易**寫入一筆 `email_outbox`（待寄）。失敗、rollback 的話這筆也不會存在。
2. commit 之後，`app.py` 在背景呼叫 `backend/outbox.py` 的 `send_pending()` 寄出，寄完標成已寄。
3. Gmail 還沒授權時信會留在 outbox，授權好之後執行 `python -m backend.outbox` 補寄。

寄信要先完成 `docs/gmail_integration.md` 的 Gmail 授權。測試學生的 email 可以在 `.env` 設 `DEMO_EMAIL=你的信箱`，`seed.py` 會用 Gmail 的 `+` 別名（`你的帳號+b11415001@gmail.com`）讓信都寄到同一個信箱。
| GET | `/my-sections`、`/sections/{id}/students` | 老師：開課清單、修課名單 |
| PUT | `/sections/{id}/grades/{student_id}` | 老師：打成績 |
| GET / POST | `/sections/{id}/auth-codes` | 老師：自己班的授權碼與使用情形、產生授權碼（`{"count": 1~10}`；每班未使用的最多 50 組） |

POST 的 body 可以給 `section_id` 或 `code`（課碼）擇一。身分一律從 session 取得，不從網址或 body 取得。

依業師建議，**不提供一次列出全部課程的查詢**（太多人同時使用會拖垮伺服器），網頁上只能輸入課碼。

### 測試

```bash
python -m unittest tests.test_instructor_grade_adapter tests.test_instructor_grade_workflow tests.test_instructor_interface
# 老師網頁、授權碼、學生＋老師整合（都用 mock，不碰資料庫）
python -m unittest tests.test_instructor_web tests.test_instructor_auth_codes tests.test_student_instructor_integration
```

`tests/test_instructor_tools.py` 需要資料庫裡已有資料（1151 學期 section 1 有指派老師、另一位老師、一位學生），要等 `seed.py` 完成後才能跑。

## 資料庫

`database/schema.sql` 是唯一的依據，程式裡的 SQL 都要照這份的表格和欄位名稱。

| 表格 | 內容 |
|---|---|
| `users` | 登入帳號（學生／老師），密碼存雜湊 |
| `departments` | 系所：cs 資工（15）、et 電子（02）、tx 材料（04） |
| `students` | 學生；入學年、系所代碼、班別、座號由學號自動算出 |
| `instructors` | 老師 |
| `periods` | 節次 1–10、A–D 的上下課時間 |
| `courses` | 課程（課碼前 6 碼，含英文課名 `title_en`） |
| `sections` | 開課班級（完整課碼 `section_code`、班別 `section_no`、人數上限） |
| `section_eligible_classes` | 可選班級／分班規則，搭配函式 `is_eligible(學生, 班級, 是否初選)`；`add_drop_only` 標示只在加退選有效的規則 |
| `section_instructors` | 班級與老師（一班可以有多位老師） |
| `schedules` | 上課時段（星期＋節次＋教室） |
| `enrollments` | 選課紀錄與成績（退選保留紀錄，`status = 'dropped'`） |
| `authorization_codes` | 授權碼（每組只能用一次） |
| `term_phases` | 每位學生目前的選課階段（初選／加退選） |
| `wishlists` | 待選清單 |
| `first_round_choices` | 初選志願與抽籤結果 |

### 學號格式

`B YYY DD X ZZ`，例如 `B11502007`：B 大學部、115 入學、02 電子系、0 甲班、07 號。

### 學期格式

`1151` = 115 學年度第 1 學期。

## 選課規則

| 規則 | 一般加選 | 授權碼加選 | 初選抽籤 |
|---|---|---|---|
| 選課階段（加退選才能加退選、初選才能改志願） | 檢查 | 檢查 | — |
| 不開放電腦選課、需授權碼、限本系生 | 檢查 | 略過 | 檢查 |
| 可選班級＋備註（系所、年級、班別、學號單雙號／除 N 餘 R） | 檢查 | 略過 | 檢查 |
| 人數上限 | 檢查 | 略過 | 略過（demo） |
| 衝堂 | 檢查 | **檢查** | 檢查 |
| 18 學分上限 | 檢查 | **檢查** | 檢查 |
| 同一門課只能選一班 | 檢查 | 檢查 | 檢查 |

- 備註「加退選開放外系／全校大三、大四…」的課（軟物質科學、電子材料、陶瓷材料、半導體元件）：可選班級裡的「各系三+」只在**加退選**有效，初選只開放本系。seed 把這些規則標成 `add_drop_only`，初選登記、抽籤呼叫 `is_eligible(..., true)` 時不算。
- 不能選的課（不符合可選班級、已選上等）不能加入待選清單，也不能登記志願；待選清單、agent「我能選的課」依學生目前的階段判斷。
- 加選成功會從待選清單移除，退選會放回待選清單。

- 修改選課時，先 `SELECT ... FOR UPDATE` 鎖學生那一列，再讀選課紀錄（詳見 `docs/service_contract.md`）。
- 退選後再加選同一班：`UPDATE` 原本那筆紀錄，不是 `INSERT`。

## 分工

| | A：學生功能 | B：老師功能 |
|---|---|---|
| Service | 衝堂、學分、加退選、課表 | 修課名單、打成績 |
| Agent | 學生 tools、英文指令、反問與確認節點 | 老師 tools、錯誤處理節點、權限 |
| 網頁 | 學生網頁（初選、加退選、授權碼、選課清單） | 老師網頁、聊天視窗 |
| 其他 | | Gmail 確認信 |

## 合併組員程式時的修改（instructor_delivery_20261208）

B 交付的老師端程式是照舊版 schema 寫的，合併進來時改成符合 `database/schema.sql`。
Python 這邊的欄位名稱（`credits`、`section_number` 等）用 SQL 別名維持不變，所以 agent、adapter 不用改。

### `backend/instructor_service.py`（SQL）

| 函式 | 原本 | 改成 |
|---|---|---|
| `list_my_sections` | `sections.instructor_id`（一班一位老師） | 透過 `section_instructors` 找老師的班（一班可以有多位老師） |
| | `c.credits` | `c.credit AS credits` |
| | `sec.section_number` | `sec.section_no AS section_number` |
| | `schedules.start_time` / `end_time` | JOIN `periods` 取上下課時間，依 `periods.sort_order` 排序 |
| `list_students` | `JOIN instructors ON instructor_id = sec.instructor_id` 判斷權限 | 用 `EXISTS (section_instructors ...)` 判斷登入的老師是否為這班的老師之一 |
| `set_grade` | `SELECT ... FROM sections JOIN instructors ... FOR SHARE OF sec, i` | 先 `FOR SHARE` 鎖 section，再查 `section_instructors` 並 `FOR SHARE OF si, i` 鎖指派紀錄；鎖的順序（先鎖學生）不變 |

### 學期與課碼範例

學期格式從 `2026-Fall` 改成 `1151`，課碼範例從 `CS101 section 01` 改成 `CS2002 section 301`：

- `agent/instructor_grade_adapter.py`：輸入格式錯誤時的提示範例
- `tests/test_instructor_grade_adapter.py`、`tests/test_instructor_interface.py`、`tests/test_instructor_tools.py`
- `docs/service_contract.md`、`docs/instructor_agent_integration.md`

### 其他

- `tests/test_instructor_tools.py`：檢查測試資料的 SQL 從 `JOIN instructors USING (instructor_id)` 改成透過 `section_instructors`
- `docs/service_contract.md`：「existing seven-table schema」改成註明以 `database/schema.sql` 為準
- B 原本的 `README.md` 改名為 `docs/instructor_delivery.md`

### 沒有修改

`agent/` 其餘程式、`database/db_connection.py` 維持 B 交付的版本。
`backend/service_contracts.py` 之後由 A 加了學生端的錯誤碼（`wrong_phase`、`not_eligible`、`already_in_list` 等），以及 `CourseSection`、`CourseEnrollment` 的欄位（`section_code`、`title_en` 等，都放在最後並有預設值，不影響 B 的程式和測試）。
修改後 29 個 unit tests 全部通過；SQL 另外在 PostgreSQL 上用測試資料驗證過（合開課程、退選學生、跨學期、無權限等情況）。

## 進度

- [x] 資料庫結構 `schema.sql`
- [x] 課程資料（含可選班級、英文課名）
- [x] 老師 service 與 agent（已改成符合 `schema.sql`）
- [x] `seed.py`：xlsx → 資料庫，建立測試帳號、必修預選、demo 授權碼
- [x] 學生 service（加退選、初選志願、抽籤、授權碼、待選清單、選課清單）
- [x] FastAPI 後端與 API，學生網頁改接 API
- [x] 學生 agent（查詢）、每頁右下角的聊天泡泡（`/chat`）
- [x] 學生 agent 加退選（先預覽、按確認才執行）
- [x] 教師網頁（`instructor.html`：授課清單、名單及分頁、成績確認、Excel 匯出和授權碼管理）
- [x] 教師 Agent 查詢與人工確認評分
- [x] Gmail：郵寄選課清單、加退選確認信（commit 之後才寄，outbox）
- [ ] Google Calendar（有空再做）
