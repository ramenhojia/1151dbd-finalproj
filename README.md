# 大學選課系統（資料庫期末專題）

仿台科大選課系統的選課網站，學生可以用**網頁**或**英文自然語言（agent）**選課，兩邊共用同一個 PostgreSQL 資料庫。

- 擋衝堂、18 學分上限、人數上限、分班規則（可選班級＋備註）
- 初選登記志願 → 抽籤 → 加退選、授權碼選課
- 老師查詢修課名單、打成績（agent 改成績前需確認）
- 加選成功寄 Gmail 確認信

只在本機執行，不部署到網路上。

## 技術

| 部分 | 使用 |
|---|---|
| 資料庫 | PostgreSQL（`database/schema.sql`） |
| 後端 | Python、psycopg 3、FastAPI（規劃中） |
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
│   ├── service_contracts.py  共用型別：Principal、Result、錯誤碼、CourseService 介面
│   └── instructor_service.py 老師功能：開課清單、修課名單、打成績
├── agent/                    LangGraph agent（目前為老師端）
├── frontend/                 網頁（目前為靜態頁，資料存在瀏覽器 localStorage）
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
```

測試連線，然後建立表格並匯入資料（`seed.py` 會先執行 `schema.sql`，**舊資料會全部刪除**）：

```bash
python database/db_connection.py      # 顯示 Database connection test passed. 表示連線成功
python database/seed.py
```

匯入後的測試帳號（密碼都是 `1234`）：

| 帳號 | 說明 |
|---|---|
| `B11502003`、`B11502005`、`B11502012` | 電子一甲 03、05、12 號（物理實習限學號除 4 餘 3、微積分限單號） |
| `B11402101`、`B11402102` | 電子二乙 01、02 號 |
| `B11302001`、`B11202001` | 電子三甲、電子四甲 |
| `B11515001`、`B11415001`、`B11415102`、`B11215003` | 資工一甲、資工二甲、資工二乙、資工四甲 |
| `B11504001`、`B11404001`、`B11404002`、`B11304012` | 材料一甲、材料二甲 01（單號）、02（雙號）、材料三甲 |
| `teacher1`、`teacher2` … | 老師（依 excel 授課教師出現順序） |

## 執行

### 前端（目前為靜態頁）

直接用瀏覽器開啟 `frontend/index.html`、`frontend/login.html`，或用 VS Code Live Server。

| 頁面 | 檔案 |
|---|---|
| 登入 | `frontend/login.html` |
| 首頁 | `frontend/index.html` |
| 初選登記選課 | `frontend/first_round.html` |
| 加退選課 | `frontend/add_drop.html` |
| 授權碼選課 | `frontend/auth_code.html` |

目前課程是 `frontend/static/js/courses.js` 裡的範例資料，標 `TODO` 的地方之後改成呼叫後端 API。

### 測試

```bash
python -m unittest tests.test_instructor_grade_adapter tests.test_instructor_grade_workflow tests.test_instructor_interface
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
| `section_eligible_classes` | 可選班級／分班規則，搭配函式 `is_eligible(學生, 班級)` |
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

| 規則 | 一般加選 | 授權碼加選 |
|---|---|---|
| 可選班級＋備註（系所、年級、班別、學號單雙號／除 N 餘 R） | 檢查 | 略過 |
| 人數上限 | 檢查 | 略過 |
| 衝堂 | 檢查 | **檢查** |
| 18 學分上限 | 檢查 | **檢查** |
| 同一門課只能選一班 | 檢查 | 檢查 |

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

`agent/` 其餘程式、`backend/service_contracts.py`、`database/db_connection.py` 維持 B 交付的版本。
修改後 29 個 unit tests 全部通過；SQL 另外在 PostgreSQL 上用測試資料驗證過（合開課程、退選學生、跨學期、無權限等情況）。

## 進度

- [x] 資料庫結構 `schema.sql`
- [x] 課程資料（含可選班級、英文課名）
- [x] 學生前端頁面（靜態版）
- [x] 老師 service 與 agent（已改成符合 `schema.sql`）
- [x] `seed.py`：xlsx → 資料庫，建立測試帳號
- [ ] 授權碼、必修預選的測試資料
- [ ] 學生 service（加退選、初選、授權碼、抽籤）
- [ ] FastAPI 後端與 API，前端改接 API
- [ ] 學生 agent tools
- [ ] 每頁右下角的聊天泡泡（`/api/chat`）
- [ ] 老師網頁
- [ ] Gmail 確認信
