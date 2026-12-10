# student_tools.py
# 學生 agent 的工具 ( 給 LLM 呼叫 )：只會呼叫 backend/student_service.py，規則都在 service 裡
#
# 身分：登入者由伺服器放進 StudentToolContext ( 從 session 來 )，LLM 沒辦法指定是哪個學生
# 輸出：只留 LLM 需要的欄位、用英文課名，避免小模型被太多資料搞混

import re
from dataclasses import dataclass, field
from typing import Any

from langchain.tools import ToolRuntime, tool

from backend import student_service
from backend.service_contracts import Principal, Result


@dataclass(frozen=True, slots=True)
class StudentToolContext:
    """每次呼叫 agent 時由伺服器帶入 ( 登入學生、目前學期、學生這次的訊息 )"""

    principal: Principal
    term: str
    message: str = ''                               # 學生的原始訊息 ( 檢查課碼、授權碼是不是學生自己給的 )
    pending: dict = field(default_factory=dict)     # 加退選工具放「等待確認」的動作，由 interface 取出


DAY_NAMES = ['', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']


def _failure(result: Result) -> dict[str, Any]:
    return {'ok': False, 'code': result.code, 'message': result.message}


def _context(runtime) -> StudentToolContext | None:
    context = runtime.context
    return context if isinstance(context, StudentToolContext) else None


def _schedule_text(schedules) -> str:
    # 同一天連續的節次合併：Wed 14:20-17:10
    by_day = {}
    for s in schedules:
        by_day.setdefault(s.day_of_week, []).append((s.start_time, s.end_time))
    parts = []
    for day, slots in sorted(by_day.items()):
        slots.sort()
        parts.append(f"{DAY_NAMES[day]} {slots[0][0]:%H:%M}-{slots[-1][1]:%H:%M}")
    return ', '.join(parts) or 'TBA'


@tool
def search_courses(keyword: str, runtime: ToolRuntime[StudentToolContext]) -> dict[str, Any]:
    """Search this term's course sections by course code (e.g. CS3026701) or course title. Returns at most 20 sections."""
    context = _context(runtime)
    if context is None:
        return {'ok': False, 'code': 'unauthenticated', 'message': 'Authentication is required.'}
    result = student_service.search_courses(context.principal, keyword, context.term)
    if not result.ok:
        return _failure(result)
    sections = [
        {
            'code': s.section_code,
            'title': s.title_en or s.title,
            'credits': s.credits,
            'schedule': _schedule_text(s.schedules),
            'enrolled': s.enrolled_count,
            'capacity': s.capacity if s.capacity else 'unlimited',
            'seats_left': max(s.capacity - s.enrolled_count, 0) if s.capacity else 'unlimited',
        }
        for s in result.data
    ]
    return {'ok': True, 'count': len(sections), 'limit': student_service.SEARCH_LIMIT, 'sections': sections}


@tool
def list_my_courses(runtime: ToolRuntime[StudentToolContext]) -> dict[str, Any]:
    """List the courses the student is currently enrolled in this term, with total credits."""
    context = _context(runtime)
    if context is None:
        return {'ok': False, 'code': 'unauthenticated', 'message': 'Authentication is required.'}
    result = student_service.list_course_table(context.principal, context.term)
    if not result.ok:
        return _failure(result)
    courses = [
        {
            'code': c['section_code'],
            'title': c['title_en'] or c['title'],
            'credits': c['credits'],
            'required': c['is_required'],
            'periods': c['times'] or 'TBA',
            'room': c['rooms'] or 'TBA',
        }
        for c in result.data['courses']
    ]
    return {
        'ok': True,
        'courses': courses,
        'total_credits': result.data['total_credits'],
        'credit_limit': student_service.MAX_CREDITS,
    }


# return_direct：工具的結果直接當作回答，不再交給模型轉述
# ( 測試時 3B 模型轉述清單會把額滿的課列成可選、把學分講錯 )
# 要不要呼叫這個工具還是由模型判斷
@tool(return_direct=True)
def list_available_courses(runtime: ToolRuntime[StudentToolContext]) -> str:
    """List courses this student is allowed to take this term, grouped into available, full, schedule conflict, and over the credit limit. Use this when the student asks what courses they can take."""
    context = _context(runtime)
    if context is None:
        return 'Authentication is required.'
    result = student_service.list_available_courses(context.principal, context.term)
    if not result.ok:
        return f'Sorry, I could not load your available courses ({result.message})'

    def line(c):
        text = f"• {c['section_code']} {c['title_en'] or c['title']} ({c['credits']} credits, {c['times'] or 'TBA'})"
        if c['conflicts_with']:
            text += f" - conflicts with {', '.join(c['conflicts_with'])}"
        return text

    groups = [
        ('available', 'You can take:' if result.data['phase'] == 'add-drop' else 'You can register for:'),
        ('full', 'Full:'),
        ('conflict', 'Schedule conflict:'),
        ('credit_limit', 'Over the 18-credit limit:'),
    ]
    parts = []
    if not any(c['status'] == 'available' for c in result.data['sections']):
        parts.append('No courses are available for you to take right now.')
    for status, title in groups:
        items = [line(c) for c in result.data['sections'] if c['status'] == status]
        if items:
            parts.append('\n'.join([title, *items]))

    total, limit = result.data['total_credits'], result.data['credit_limit']
    parts.append(f'You have {total} of {limit} credits ({max(limit - total, 0)} remaining).')
    if len(result.data['sections']) >= student_service.SEARCH_LIMIT:
        parts.append(f'Showing the first {student_service.SEARCH_LIMIT} courses.')
    return '\n\n'.join(parts)


@tool
def get_my_phase(runtime: ToolRuntime[StudentToolContext]) -> dict[str, Any]:
    """Get the student's current registration phase: first-round (register course choices) or add-drop."""
    context = _context(runtime)
    if context is None:
        return {'ok': False, 'code': 'unauthenticated', 'message': 'Authentication is required.'}
    result = student_service.get_phase(context.principal, context.term)
    if not result.ok:
        return _failure(result)
    names = {'first': 'first-round', 'add-drop': 'add-drop'}
    return {'ok': True, 'phase': names.get(result.data, result.data)}


# ----------------
# 加退選 ( 只產生預覽，不會寫入 )
#   工具先「試跑」一次加退選 ( student_service.check_add_course / check_drop_course，一定 rollback )
#   可以的話把要做的事放進 context.pending，聊天視窗顯示「確認 / 取消」按鈕
#   學生按確認，backend/app.py 才呼叫真正的 add_course / drop_course ( StudentAgentInterface.confirm )
# return_direct：預覽文字直接當回答，不讓模型改寫 ( 小模型會說成「已經加選了」 )
# ----------------
COURSE_CODE = re.compile(r'\b[A-Za-z]{2}[0-9][0-9A-Za-z]{6}\b')      # ex: CS3026701、ET163A010
AUTH_CODE = re.compile(r'^[A-Za-z0-9]{4,16}$')


DROP_WORDS = re.compile(r'\b(drop|dropping|withdraw|remove)\b', re.IGNORECASE)
ADD_WORDS = re.compile(r'\b(add|adding|enrol+|enrol+ing|register|sign\s*up)\b', re.IGNORECASE)


def codes_in(message):
    # 訊息裡的課碼 ( 大寫、去重、照出現順序 )
    return list(dict.fromkeys(m.upper() for m in COURSE_CODE.findall(message)))


def one_at_a_time_reply(message, codes):
    # 一次只處理一門課：訊息裡有兩個以上課碼時回這段，請學生一門一門送
    # ( 一次多門要處理「部分成功」和合計學分，3B 模型也常漏掉其中一門 )
    # 每個課碼用它前面最近的動詞 ex: "drop CS3026701 and add CS3008701" → Drop CS3026701、Add CS3008701
    verbs = []
    for code in codes:
        before = message[:message.upper().index(code)]
        last_drop = max((m.end() for m in DROP_WORDS.finditer(before)), default=-1)
        last_add = max((m.end() for m in ADD_WORDS.finditer(before)), default=-1)
        verbs.append('Drop' if last_drop > last_add else 'Add')
    action = ' or '.join(sorted({v.lower() for v in verbs}))      # add / drop / add or drop
    examples = ', then '.join(f'"{verb} {code}"' for verb, code in zip(verbs, codes))
    return (f'You mentioned {len(codes)} courses ({", ".join(codes)}). I can {action} one course at a time. '
            f'Please send them one by one: {examples}.')


def _pick_code(context):
    # 課碼只採用學生訊息裡的 ( 剛好一個 )；模型自己填的不算，避免它自己挑一門課
    codes = codes_in(context.message)
    return codes[0] if len(codes) == 1 else None


def _title_from_message(context, course):
    # 模型給的課名要真的出現在學生的訊息裡才用
    words = (course or '').strip()
    return words if len(words) >= 3 and words.lower() in context.message.lower() else None


def _search_by_title(context, title):
    # 用課名找：剛好一班 → 課碼；多班 → 請學生給課碼
    result = student_service.search_courses(context.principal, title, context.term)
    if not result.ok or not result.data:
        return None, f'I could not find a course matching "{title}".'
    if len(result.data) > 1:
        codes = ', '.join(s.section_code for s in result.data[:5])
        return None, f'Several sections match "{title}" ({codes}). Which one? Please give the course code.'
    return result.data[0].section_code, None


def _describe(context, code):
    # 課碼 → (section_id, 英文課名, 學分, 上課時間)；找不到回傳 None
    result = student_service.search_courses(context.principal, code, context.term)
    if result.ok:
        for s in result.data:
            if s.section_code == code:
                return s.section_id, s.title_en or s.title, s.credits, _schedule_text(s.schedules)
    return None


def _match_my_course(context, course):
    # 退選時可以用課名：在已選的課裡找 ( 只有一門才算 )
    #   1. 完整課名 ( 英文或中文 ) 出現在學生的訊息裡
    #   2. 模型給的文字真的在學生訊息裡，而且是課名的一部分 ( ex: computer graphics )
    result = student_service.list_course_table(context.principal, context.term)
    if not result.ok:
        return None
    text = context.message.lower()
    part = _title_from_message(context, course)
    part = part.lower() if part else None

    def matches(c):
        title_en, title = (c['title_en'] or '').lower(), c['title'] or ''
        if (title_en and title_en in text) or (title and title in context.message):
            return True
        return bool(part) and (part in title_en or part in title.lower())

    found = [c['section_code'] for c in result.data['courses'] if matches(c)]
    return found[0] if len(found) == 1 else None


@tool(return_direct=True)
def request_add_course(course: str, runtime: ToolRuntime[StudentToolContext], auth_code: str = '') -> str:
    """Prepare to add (enroll in) a course section by its course code, e.g. CS3026701. Pass auth_code only if the student gave an authorization code. The student must press Confirm before anything changes."""
    context = _context(runtime)
    if context is None:
        return 'Authentication is required.'
    if len(codes_in(context.message)) > 1:        # 一次一門 ( interface 已經先擋，這裡再保險一次 )
        return one_at_a_time_reply(context.message, codes_in(context.message))
    code = _pick_code(context)
    if code is None:
        title = _title_from_message(context, course)
        if title is None:
            return 'Which course do you want to add? Please give the course code, for example: Add CS3026701.'
        code, problem = _search_by_title(context, title)
        if problem:
            return problem
    info = _describe(context, code)
    if info is None:
        return f'I could not find course {code} this term.'
    section_id, title, credits, schedule = info

    # 授權碼要真的出現在學生的訊息裡才用 ( 避免模型自己編 )
    auth = auth_code.strip().upper() if isinstance(auth_code, str) else ''
    if not AUTH_CODE.match(auth) or auth not in context.message.upper():
        auth = ''

    check = student_service.check_add_course(context.principal, section_id, auth or None)
    if not check.ok:
        return f'You cannot add {code} {title}: {check.message}'

    context.pending.update(action='add', section_id=section_id, auth_code=auth or None, code=code, title=title)
    return (f"Add {code} {title} ({credits} credits, {schedule})"
            + (f' with authorization code {auth}' if auth else '')
            + f'? Your total will be {check.data.total_credits} credits. Press Confirm to add it.')


@tool(return_direct=True)
def request_drop_course(course: str, runtime: ToolRuntime[StudentToolContext]) -> str:
    """Prepare to drop one of the student's enrolled courses, by course code (e.g. CS2002301) or course title. The student must press Confirm before anything changes."""
    context = _context(runtime)
    if context is None:
        return 'Authentication is required.'
    if len(codes_in(context.message)) > 1:        # 一次一門 ( interface 已經先擋，這裡再保險一次 )
        return one_at_a_time_reply(context.message, codes_in(context.message))
    code = _pick_code(context) or _match_my_course(context, course)
    if code is None:
        return 'Which course do you want to drop? Please give the course code, for example: Drop CS2002301.'
    info = _describe(context, code)
    if info is None:
        return f'I could not find course {code} this term.'
    section_id, title, credits, schedule = info

    check = student_service.check_drop_course(context.principal, section_id)
    if not check.ok:
        return f'You cannot drop {code} {title}: {check.message}'

    context.pending.update(action='drop', section_id=section_id, auth_code=None, code=code, title=title)
    return (f'Drop {code} {title} ({credits} credits, {schedule})? '
            f'Your total will be {check.data.total_credits} credits. Press Confirm to drop it.')


STUDENT_TOOLS = [search_courses, list_available_courses, list_my_courses, get_my_phase,
                 request_add_course, request_drop_course]
