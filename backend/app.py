# app.py
# 網頁入口 ( FastAPI )：提供頁面、登入、REST API
# 只負責「取出登入者 → 呼叫 service → 把 Result 轉成 JSON」，選課規則都在 service 裡
#
# 執行 ( 在專案根目錄 finalproj/ ):
#   uvicorn backend.app:app --reload
# 開啟 http://127.0.0.1:8000/          API 測試頁 http://127.0.0.1:8000/docs

import os
import secrets
from dataclasses import asdict
from decimal import Decimal
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv
from fastapi import BackgroundTasks, Depends, FastAPI, Form, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.sessions import SessionMiddleware

from agent.instructor_interface import InstructorAgentInterface
from backend import auth_service, instructor_service, outbox, student_service
from backend.instructor_agent_routes import create_instructor_agent_router
from backend.instructor_web import InstructorSessions, grades_workbook
from backend.service_contracts import Principal, Result


ROOT = Path(__file__).resolve().parent.parent       # 專案根目錄 finalproj/
FRONTEND = ROOT / 'frontend'
load_dotenv(ROOT / '.env')

TERM = os.environ.get('CURRENT_TERM', '1151')       # 目前學期

# 需要登入才能看的頁面 ( 都在 frontend/ 底下 )，依身分分開：開到另一種身分的頁面會被導回自己的首頁
STUDENT_PAGES = {'index.html', 'first_round.html', 'add_drop.html', 'auth_code.html', 'course_list.html'}
HOME_PAGE = {'student': '/index.html', 'instructor': '/instructor.html'}      # 登入後的首頁

# Result.code → HTTP 狀態碼
HTTP_STATUS = {
    'ok': 200,
    'invalid_input': 400, 'invalid_code': 400,
    'unauthenticated': 401,
    'forbidden': 403, 'wrong_phase': 403, 'not_eligible': 403, 'dept_only': 403,
    'section_closed': 403, 'code_required': 403,
    'not_found': 404,
    'already_enrolled': 409, 'not_enrolled': 409, 'duplicate_course': 409,
    'credit_limit': 409, 'schedule_conflict': 409, 'section_full': 409, 'code_used': 409,
    'already_in_list': 409,
    'internal_error': 500,
    'email_failed': 502,
    'retryable_conflict': 503,
}


app = FastAPI(title='NTUST Course Registration (demo)')
SESSION_MAX_AGE = 8 * 60 * 60
instructor_sessions = InstructorSessions(SESSION_MAX_AGE)
instructor_agent = InstructorAgentInterface()

# session：登入後把 user_id、role 存在簽章過的 cookie，使用者改不了內容
# SESSION_SECRET 寫在 .env；沒設定就每次啟動隨機產生 ( 重開伺服器後要重新登入 )
app.add_middleware(
    SessionMiddleware,
    secret_key=os.environ.get('SESSION_SECRET') or secrets.token_hex(32),
    same_site='lax',
    max_age=SESSION_MAX_AGE,     # 8 小時後自動登出
)

# /static/... 對應 frontend/static/ ( css、js、圖片 )
app.mount('/static', StaticFiles(directory=FRONTEND / 'static'), name='static')


# ----------------
# 共用小函式
# ----------------

# Result → JSON ( jsonable_encoder 會處理成績 Decimal、上課時間 time )
def respond(result: Result):
    return JSONResponse(
        jsonable_encoder(asdict(result)),
        status_code=HTTP_STATUS.get(result.code, 500),
    )


# 沒登入時丟出，由下面的 handler 統一回傳 401
class NotLoggedIn(Exception):
    pass


@app.exception_handler(NotLoggedIn)
def not_logged_in(request: Request, exc: NotLoggedIn):
    return respond(Result(False, 'unauthenticated', 'Please log in.', None))


# 登入者一律從 session 取得，不從網址、request body 或 LLM 取得
def current_principal(request: Request) -> Principal | None:
    user = request.session.get('user')
    if not user:
        return None
    if user['role'] == 'instructor' and instructor_sessions.get(request) is None:
        return None
    return Principal(user['user_id'], user['role'])


# API 用：Depends(require_user)，沒登入直接回 401
def require_user(request: Request) -> Principal:
    principal = current_principal(request)
    if principal is None:
        raise NotLoggedIn()
    return principal


# ----------------
# 頁面、登入、登出
# ----------------

# 進入登入頁 = 登出 ( 各頁導覽列的「登出」目前連到 login.html )
@app.get('/login', include_in_schema=False)
@app.get('/login.html', include_in_schema=False)
def login_page(request: Request):
    instructor_sessions.end(request)
    return FileResponse(FRONTEND / 'login.html')


# login.html 的表單：<form method="POST" action="/login">，欄位 name="Username" / "Password"
@app.post('/login', include_in_schema=False)
def login(request: Request, Username: str = Form(''), Password: str = Form('')):
    result = auth_service.authenticate(Username, Password)
    if not result.ok:
        # 303：讓瀏覽器用 GET 回到登入頁；?error= 之後可以讓頁面顯示錯誤訊息
        return RedirectResponse(f'/login.html?error={result.code}', status_code=303)

    instructor_sessions.end(request)
    request.session['user'] = {'user_id': result.data.user_id, 'role': result.data.role}
    if result.data.role == 'instructor':
        instructor_sessions.start(request)
    return RedirectResponse(HOME_PAGE.get(result.data.role, '/login.html'), status_code=303)


@app.get('/logout', include_in_schema=False)
def logout(request: Request):
    instructor_sessions.end(request)
    return RedirectResponse('/login.html', status_code=303)


@app.get('/', include_in_schema=False)
def home(request: Request):
    principal = current_principal(request)
    return RedirectResponse(HOME_PAGE.get(principal.role, '/login.html') if principal else '/login.html', status_code=303)


# ----------------
# API：登入者、選課階段
# ----------------

@app.get('/me', tags=['me'])
def me(principal: Principal = Depends(require_user)):
    return respond(auth_service.get_profile(principal))


@app.get('/phase', tags=['me'])
def get_phase(principal: Principal = Depends(require_user)):
    return respond(student_service.get_phase(principal, TERM))


class PhaseBody(BaseModel):
    phase: Literal['first', 'add-drop']


# 只能往前：first → add-drop ( 切換時抽籤，data.lottery 是抽籤結果 )
@app.put('/phase', tags=['me'])
def set_phase(body: PhaseBody, principal: Principal = Depends(require_user)):
    return respond(student_service.set_phase(principal, TERM, body.phase))


# 重置我的選課，回到初選 ( 重新預選必修，data.required 是預選的課 )
@app.post('/phase/reset', tags=['me'])
def reset_phase(principal: Principal = Depends(require_user)):
    return respond(student_service.reset_phase(principal, TERM))


# ----------------
# API：查課、加退選 ( 學生 )
# ----------------

# GET /courses?q=data structures ( agent 用；最多回傳 20 班，關鍵字不能空白 )
@app.get('/courses', tags=['student'])
def search_courses(q: str, principal: Principal = Depends(require_user)):
    return respond(student_service.search_courses(principal, q, TERM))


# 我的選課清單
@app.get('/enrollments', tags=['student'])
def my_courses(principal: Principal = Depends(require_user)):
    return respond(student_service.list_my_courses(principal, TERM))


# 加選：section_id 和 code 擇一
#   {"section_id": 4}                    表格上的按鈕 ( 已經知道 id )
#   {"code": "CS2002301"}                使用者自己輸入課碼
#   {"code": "...", "auth_code": "..."}  授權碼選課
class EnrollBody(BaseModel):
    section_id: int | None = None
    code: str | None = None
    auth_code: str | None = None


# body 的 section_id / code 擇一 → 回傳 (section_id, None) 或 (None, 錯誤的 Result)
def resolve_section(principal, body):
    if (body.section_id is None) == (body.code is None):
        return None, Result(False, 'invalid_input', 'Provide either section_id or code.', None)
    if body.section_id is not None:
        return body.section_id, None
    # 課碼 → section_id
    found = student_service.find_section(principal, body.code, TERM)
    return (found.data, None) if found.ok else (None, found)


# 加選成功 ( 已經 commit ) 之後，回應送出後在背景寄 outbox 裡的確認信，不會拖慢加選
@app.post('/enrollments', tags=['student'])
def add_course(body: EnrollBody, background: BackgroundTasks, principal: Principal = Depends(require_user)):
    section_id, error = resolve_section(principal, body)
    if error:
        return respond(error)
    auth_code = body.auth_code.strip() if body.auth_code else None     # 空字串當作沒填
    result = student_service.add_course(principal, section_id, auth_code or None)
    if result.ok:
        background.add_task(outbox.send_pending)
    return respond(result)


# 退選成功 ( 已經 commit ) 之後，一樣在背景寄確認信
@app.delete('/enrollments/{section_id}', tags=['student'])
def drop_course(section_id: int, background: BackgroundTasks, principal: Principal = Depends(require_user)):
    result = student_service.drop_course(principal, section_id)
    if result.ok:
        background.add_task(outbox.send_pending)
    return respond(result)


# ----------------
# API：網頁用的待選清單、初選志願、選課清單 ( 學生 )
# ----------------

# section_id 和 code 擇一
class SectionBody(BaseModel):
    section_id: int | None = None
    code: str | None = None


@app.get('/wishlist', tags=['student'])
def list_wishlist(principal: Principal = Depends(require_user)):
    return respond(student_service.list_wishlist(principal, TERM))


@app.post('/wishlist', tags=['student'])
def add_to_wishlist(body: SectionBody, principal: Principal = Depends(require_user)):
    section_id, error = resolve_section(principal, body)
    if error:
        return respond(error)
    return respond(student_service.add_to_wishlist(principal, section_id))


@app.delete('/wishlist/{section_id}', tags=['student'])
def remove_from_wishlist(section_id: int, principal: Principal = Depends(require_user)):
    return respond(student_service.remove_from_wishlist(principal, section_id))


# 初選志願 ( 只有初選階段可以修改；data 裡有 priority 志願序、result 抽籤結果 )
@app.get('/choices', tags=['student'])
def list_choices(principal: Principal = Depends(require_user)):
    return respond(student_service.list_choices(principal, TERM))


@app.post('/choices', tags=['student'])
def add_choice(body: SectionBody, principal: Principal = Depends(require_user)):
    section_id, error = resolve_section(principal, body)
    if error:
        return respond(error)
    return respond(student_service.add_choice(principal, section_id))


@app.delete('/choices/{section_id}', tags=['student'])
def remove_choice(section_id: int, principal: Principal = Depends(require_user)):
    return respond(student_service.remove_choice(principal, section_id))


class MoveBody(BaseModel):
    direction: Literal['up', 'down']


# 調整志願序：和前一個 ( up ) 或後一個 ( down ) 志願交換
@app.post('/choices/{section_id}/move', tags=['student'])
def move_choice(section_id: int, body: MoveBody, principal: Principal = Depends(require_user)):
    return respond(student_service.move_choice(principal, section_id, body.direction))


# 選課清單 ( 功課表 )：已選上的課、總學分、節次時間
@app.get('/course-table', tags=['student'])
def course_table(principal: Principal = Depends(require_user)):
    return respond(student_service.list_course_table(principal, TERM))


# ----------------
# API：郵寄選課清單 ( 選課清單頁的「郵寄」按鈕 )
#   1. student_service.build_course_table_email() 組好信件 data = {'to', 'subject', 'body'}
#      to 是登入學生本人的 students.email ( 後端從資料庫查，不接受前端指定 )
#   2. 用 B 的 gmail/gmail_service.py 寄出 ( 寄件人是授權過的 Gmail，見 docs/gmail_integration.md )
#   寄信失敗 ( 套件沒裝、還沒授權、Gmail API 錯誤 ) 回傳 email_failed，前端顯示錯誤訊息
#   這裡只讀資料庫、沒有交易，所以可以直接寄；加選確認信要等 commit 之後才寄
# ----------------
@app.post('/course-table/email', tags=['student'])
def email_course_table(principal: Principal = Depends(require_user)):
    prepared = student_service.build_course_table_email(principal, TERM)
    if not prepared.ok:
        return respond(prepared)
    email = prepared.data

    # 用到才 import：沒裝 Google 套件時，其他功能照常可以用
    try:
        from gmail.gmail_service import GmailNotificationService
    except ImportError:
        return respond(Result(False, 'email_failed',
                              'Gmail packages are not installed. Run: pip install -r requirements.txt', None))

    sent = GmailNotificationService().send_email(email['to'], email['subject'], email['body'])
    if not sent['ok']:
        # sent['code']：missing_credentials、invalid_token、authorization_error、gmail_api_error 等
        return respond(Result(False, 'email_failed', f"{sent['code']}: {sent['message']}", None))

    return respond(Result(True, 'ok', f"Course table sent to {email['to']}.", {
        'to': email['to'],
        'subject': email['subject'],
        'message_id': sent['data']['message_id'],
    }))


# ----------------
# API：老師 ( 直接呼叫 B 的 instructor_service )
# ----------------

@app.get('/my-sections', tags=['instructor'])
def my_sections(principal: Principal = Depends(require_user)):
    return respond(instructor_service.list_my_sections(principal, TERM))


# GET /sections/4/students?status=enrolled ( enrolled / dropped / all )
@app.get('/sections/{section_id}/students', tags=['instructor'])
def section_students(section_id: int, status: Literal['enrolled', 'dropped', 'all'] = 'enrolled',
                     principal: Principal = Depends(require_user)):
    return respond(instructor_service.list_students(principal, section_id, status))


class GradeBody(BaseModel):
    grade: Decimal


@app.put('/sections/{section_id}/grades/{student_id}', tags=['instructor'])
def set_grade(section_id: int, student_id: int, body: GradeBody,
              principal: Principal = Depends(require_user)):
    return respond(instructor_service.set_grade(principal, section_id, student_id, body.grade))


# 授權碼：老師看自己班的授權碼與使用情形、產生新的 ( 一次 1 ~ 10 組 )
@app.get('/sections/{section_id}/auth-codes', tags=['instructor'])
def section_auth_codes(section_id: int, principal: Principal = Depends(require_user)):
    response = respond(instructor_service.list_auth_codes(principal, section_id))
    response.headers['Cache-Control'] = 'no-store'
    return response


class IssueBody(BaseModel):
    count: int = Field(strict=True, ge=1, le=instructor_service.MAX_ISSUE)


@app.post('/sections/{section_id}/auth-codes', tags=['instructor'])
def issue_auth_codes(section_id: int, body: IssueBody, principal: Principal = Depends(require_user)):
    response = respond(instructor_service.issue_auth_codes(principal, section_id, body.count))
    response.headers['Cache-Control'] = 'no-store'
    return response


# ----------------
# API：聊天泡泡 ( 每頁右下角，frontend/static/js/chat.js )
#   學生 → agent/student_interface.py ( A )，老師 → agent/instructor_interface.py ( B )
#   登入者從 session 取得，再交給 agent 的工具；LLM 沒辦法指定是誰
#   學生 agent 首次使用時建立；教師聊天與確認路由共用同一個 instance
# ----------------
_agents = {}


def _student_agent():
    if 'student' not in _agents:
        from agent.student_interface import StudentAgentInterface
        _agents['student'] = StudentAgentInterface()
    return _agents['student']


class ChatBody(BaseModel):
    message: str = Field(min_length=1, max_length=500)


@app.post('/chat', tags=['agent'])
def chat(body: ChatBody, principal: Principal = Depends(require_user)):
    if principal.role == 'student':
        return respond(_student_agent().query(principal, TERM, body.message))
    if principal.role == 'instructor':
        return respond(Result(**instructor_agent.query(principal, body.message)))
    return respond(Result(False, 'forbidden', 'Unsupported role.', None))


class ConfirmBody(BaseModel):
    id: str = Field(min_length=32, max_length=32)
    approved: bool


# 聊天視窗的「確認 / 取消」：agent 預覽過的加退選，學生按確認才真的執行 ( 只有學生 )
@app.post('/chat/confirm', tags=['agent'])
def chat_confirm(body: ConfirmBody, background: BackgroundTasks, principal: Principal = Depends(require_user)):
    if principal.role != 'student':
        return respond(Result(False, 'forbidden', 'Student access is required.', None))
    result = _student_agent().confirm(principal, body.id, body.approved)
    if result.ok and body.approved:
        background.add_task(outbox.send_pending)        # 加退選確認信
    return respond(result)


# ----------------
# 教師頁面與成績下載
# ----------------
@app.get('/instructor.html', include_in_schema=False)
def instructor_page(request: Request):
    principal = current_principal(request)
    if principal is None:
        return RedirectResponse('/login.html', status_code=303)
    if principal.role != 'instructor':
        return respond(Result(False, 'forbidden', 'Instructor access is required.', None))
    return FileResponse(FRONTEND / 'instructor.html', headers={'Cache-Control': 'no-store'})


@app.get('/sections/{section_id}/grades.xlsx', tags=['instructor'])
def export_grades(section_id: int, principal: Principal = Depends(require_user)):
    if principal.role != 'instructor':
        return respond(Result(False, 'forbidden', 'Instructor access is required.', None))
    sections = instructor_service.list_my_sections(principal, TERM)
    if not sections.ok:
        return respond(sections)
    section = next((item for item in sections.data if item.section_id == section_id), None)
    if section is None:
        return respond(Result(False, 'forbidden', 'Only the assigned instructor can export grades.', None))
    roster = instructor_service.list_students(principal, section_id, 'enrolled')
    if not roster.ok:
        return respond(roster)
    return grades_workbook(section, roster.data)


@app.get('/teacher.html', include_in_schema=False)
def legacy_teacher_page(request: Request):
    principal = current_principal(request)
    destination = HOME_PAGE.get(principal.role, '/login.html') if principal else '/login.html'
    return RedirectResponse(destination, status_code=303)


app.include_router(
    create_instructor_agent_router(require_user, respond, instructor_sessions, interface=instructor_agent)
)


# ----------------
# 其他頁面 ( 放最後，避免搶走上面的路徑 )
# ----------------
@app.get('/{page}', include_in_schema=False)
def html_page(page: str, request: Request):
    if page not in STUDENT_PAGES or not (FRONTEND / page).is_file():
        return JSONResponse({'detail': 'Not Found'}, status_code=404)
    principal = current_principal(request)
    if principal is None:
        return RedirectResponse('/login.html', status_code=303)
    # 老師開學生頁面 → 導回教師首頁
    if principal.role != 'student':
        return RedirectResponse(HOME_PAGE.get(principal.role, '/login.html'), status_code=303)
    return FileResponse(FRONTEND / page)
