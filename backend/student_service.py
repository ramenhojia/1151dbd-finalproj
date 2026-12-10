# student_service.py

import random

from psycopg import Error
from psycopg.errors import DeadlockDetected, SerializationFailure

from backend.service_contracts import (
    CourseEnrollment,
    CourseSection,
    MeetingSchedule,
    Principal,
    Registration,
    Result,
)

from database.db_connection import get_connection


MAX_CREDITS = 18        # 每學期學分上限

MAX_ID = 2_147_483_647  # postgresql integer 的最大值

SEARCH_LIMIT = 20       # 查詢課程最多回傳幾班 ( 不提供一次列出全部課程的功能 )


# 交易中途發現不能選時丟出
class _Reject(Exception):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code = code
        self.msg = msg

# ----------------
# 共用檢查
# ----------------

# 是否已登入，有錯回傳 Result，沒錯回傳 None
def _check_login(principal):
    if(not isinstance(principal, Principal) or type(principal.user_id) is not int or not 1 <= principal.user_id <= MAX_ID):
        return Result(False, 'unauthenticated', 'Authentication is required.', None)

    return None

# 是否已登入且身分為學生
def _check_student(principal):
    error = _check_login(principal)
    if error:
        return error
    if principal.role != 'student':
        return Result(False, 'forbidden', 'Student access is required.', None)

    return None

# id 必須是正整數且不超過 integer 範圍
def _valid_id(value):
    return type(value) is int and 1 <= value <= MAX_ID

# 學期必須是 1 ~ 20 字的字串，且不含空字元
def _valid_term(term):
    return isinstance(term, str) and 1 <= len(term) <= 20 and '\0' not in term


# ----------------
# 查詢課程
# ----------------

# 用課號、中文或英文課名搜尋
def search_courses(principal, keyword, term):
    error = _check_login(principal)
    if error:
        return error
    if not isinstance(keyword, str) or not 1 <= len(keyword.strip()) <= 100 or '\0' in keyword:
        return Result(False, 'invalid_input', 'Invalid keyword.', None)

    if not _valid_term(term):
        return Result(False, 'invalid_input', 'Invalid term.', None)

    # 跳脫 like 的特殊字元 % _ \，讓它們被當成一般文字
    escaped = keyword.strip().replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
    pattern = f'%{escaped}%'

    try:
        with get_connection() as connection:
            rows = connection.execute(
                '''
                select sec.section_id, c.course_code, c.title, c.credit as credits,
                       sec.section_no as section_number, sec.term,
                       sec.section_code, c.title_en, sec.capacity,
                       (select count(*) from enrollments as e
                        where e.section_id = sec.section_id
                          and e.status = 'enrolled') as enrolled_count,
                       m.day_of_week, p.start_time, p.end_time
                from sections as sec
                join courses as c on c.course_id = sec.course_id
                left join schedules as m on m.section_id = sec.section_id
                left join periods as p on p.period_code = m.period_code
                where sec.section_id in (
                    -- 最多 20 班，避免關鍵字太短 ( ex: 'a' ) 一次查出整個資料庫
                    select sec2.section_id
                    from sections as sec2
                    join courses as c2 on c2.course_id = sec2.course_id
                    where sec2.term = %(term)s
                      and (sec2.section_code ilike %(pattern)s
                           or c2.title ilike %(pattern)s
                           or c2.title_en ilike %(pattern)s)
                    order by sec2.section_code
                    limit %(limit)s
                )
                order by sec.section_code, m.day_of_week, p.sort_order
                ''',

                {'term': term, 'pattern': pattern, 'limit': SEARCH_LIMIT},
            ).fetchall()

    except (Error, KeyError, ValueError):
        return Result(False, 'internal_error', 'Unable to search courses.', None)

    return Result(True, 'ok', 'Courses loaded.', _group_sections(rows))

# 一班有多個上課時段 → 查出來是多列，合併成一個 CourseSection
def _group_sections(rows):
    sections = {}
    for row in rows:
        section_id = row['section_id']
        if section_id not in sections:
            sections[section_id] = CourseSection(
                section_id=section_id,
                course_code=row['course_code'],
                title=row['title'],
                credits=row['credits'],
                section_number=row['section_number'],
                term=row['term'],
                schedules=[],
                section_code=row['section_code'],
                title_en=row['title_en'],
                capacity=row['capacity'],
                enrolled_count=row['enrolled_count'],
            )
        if row['day_of_week'] is not None:
            sections[section_id].schedules.append(
                MeetingSchedule(row['day_of_week'], row['start_time'], row['end_time'])
            )
    return list(sections.values())


# 用完整課碼找開課班級，回傳 section_id
# 網頁輸入框、agent 聽到的課碼都先用這個換成 section_id，再呼叫 add_course / drop_course
# ex: ' cs2002301 ' → 去空白、轉大寫 → CS2002301 → 4
def find_section(principal, code, term):
    error = _check_login(principal)
    if error:
        return error
    if not isinstance(code, str):
        return Result(False, 'invalid_input', 'Invalid course code.', None)
    code = code.strip().upper()
    if not 1 <= len(code) <= 20 or not code.isalnum():
        return Result(False, 'invalid_input', 'Invalid course code.', None)
    if not _valid_term(term):
        return Result(False, 'invalid_input', 'Invalid term.', None)

    try:
        with get_connection() as connection:
            row = connection.execute(
                'select section_id from sections where section_code = %s and term = %s',
                (code, term),
            ).fetchone()
    except (Error, KeyError, ValueError):
        return Result(False, 'internal_error', 'Unable to find the section.', None)

    if row is None:
        return Result(False, 'not_found', f'Course code {code} was not found in term {term}.', None)
    return Result(True, 'ok', 'Section found.', row['section_id'])

# ----------------
# 我的課表
# ----------------
def list_my_courses(principal, term):       # 列出學生某學期已選 ( enrolled ) 的課
    error = _check_student(principal)
    if error:
        return error
    if not _valid_term(term):
        return Result(False, 'invalid_input', 'Invalid term.', None)

    try:
        with get_connection() as connection:
            # 由登入帳號找出學生
            student = connection.execute(
                'select student_id from students where user_id = %s',
                (principal.user_id,),
            ).fetchone()

            if student is None:
                return Result(False, 'forbidden', 'A student profile is required.', None)

            rows = connection.execute(
                '''
                select sec.section_id, c.course_id, c.course_code, c.title,
                       c.credit as credits, sec.term, sec.section_no as section_number,
                       e.grade, sec.section_code, c.title_en
                from enrollments as e
                join sections as sec on sec.section_id = e.section_id
                join courses as c on c.course_id = sec.course_id
                where e.student_id = %s
                  and e.status = 'enrolled'
                  and sec.term = %s
                order by c.course_code, sec.section_no
                ''',
                (student['student_id'], term),
            ).fetchall()
    except (Error, KeyError, ValueError):
        return Result(False, 'internal_error', 'Unable to load your courses.', None)

    courses = [
        CourseEnrollment(
            section_id=row['section_id'],
            course_id=row['course_id'],
            course_code=row['course_code'],
            title=row['title'],
            credits=row['credits'],
            term=row['term'],
            section_number=row['section_number'],
            grade=row['grade'],
            section_code=row['section_code'],
            title_en=row['title_en'],
        )
        for row in rows
    ]
    return Result(True, 'ok', 'Your courses loaded.', courses)


# ----------------
# 加選
# auth_code: 授權碼，有授權碼可略過選課範圍、分班規則與人數上限
# 衝堂與學分上限有授權碼也要檢查
# ----------------
def add_course(principal, section_id, auth_code=None):
    error = _check_student(principal)
    if error:
        return error
    if not _valid_id(section_id):
        return Result(False, 'invalid_input', 'Invalid section ID.', None)
    if auth_code is not None and (not isinstance(auth_code, str) or not 1 <= len(auth_code) <= 16):
        return Result(False, 'invalid_input', 'Invalid authorization code.', None)

    # 死結或序列化衝突時重試，最多三次
    for _ in range(3):
        try:
            # 離開 with 時: 正常 → commit，有例外 → rollback
            with get_connection() as connection:
                total = _add_course(connection, principal.user_id, section_id, auth_code)
            return Result(True, 'ok', 'Course added.', Registration(section_id, total, 'enrolled'))
        
        except _Reject as e:        # 規則不通過
            return Result(False, e.code, e.msg, None)
       
        except (DeadlockDetected, SerializationFailure):         # 和別人同時操作造成死結，重試
            continue

        except (Error, KeyError, ValueError):        # 其他資料庫錯誤
            return Result(False, 'internal_error', 'Unable to add the course.', None)

    return Result(False, 'retryable_conflict', 'Unable to add the course after three attempts.', None)


# ------------------------
# 加選 return加選後的總學分
# ------------------------
def _add_course(connection, user_id, section_id, auth_code):
    # 鎖住學生，避免同一人同時送出兩次加選
    student = connection.execute(
        'select student_id, dept_code from students where user_id = %s for update',
        (user_id,),
    ).fetchone()
    if student is None:
        raise _Reject('forbidden', 'A student profile is required.')
    student_id = student['student_id']

    # 鎖住這一班，避免兩人同時搶最後一個名額
    section = connection.execute(
        '''
        select sec.section_id, sec.course_id, sec.term, sec.capacity, sec.enroll_scope,
               c.credit, d.dept_code
        from sections as sec
        join courses as c on c.course_id = sec.course_id
        join departments as d on d.dept_id = c.dept_id
        where sec.section_id = %s
        for update of sec
        ''',
        (section_id,),
    ).fetchone()
    if section is None:
        raise _Reject('not_found', 'Section not found.')
    term = section['term']

    _check_phase(connection, student_id, term)
    _check_not_enrolled(connection, student_id, section_id, section['course_id'], term)

    # 有授權碼 → 略過選課範圍、分班規則、人數上限
    if auth_code:
        _use_auth_code(connection, student_id, section_id, auth_code)
    else:
        _check_scope(section['enroll_scope'], student['dept_code'], section['dept_code'])
        _check_eligible(connection, student_id, section_id)
        _check_capacity(connection, section_id, section['capacity'])

    # 衝堂與學分上限一定要檢查
    _check_conflict(connection, student_id, section_id, term)
    total = _check_credits(connection, student_id, section['credit'], term)

    _enroll(connection, student_id, section_id)

    # 選上了就從待選清單移走
    connection.execute(
        'delete from wishlists where student_id = %s and section_id = %s',
        (student_id, section_id),
    )

    # 加選確認信：先放進 outbox ( 同一個交易 )，commit 之後才由 backend/outbox.py 寄出
    _queue_course_email(connection, student_id, section_id, 'add', total, bool(auth_code))
    return total


# 把加選 / 退選確認信寫進 email_outbox ( action: 'add' 加選 / 'drop' 退選 )
# 收件人用資料庫裡學生本人的 email；內容在當下組好，之後課程資料改了也不影響
def _queue_course_email(connection, student_id, section_id, action, total, by_auth_code=False):
    student = connection.execute(
        'select name, student_number, email from students where student_id = %s',
        (student_id,),
    ).fetchone()
    course = _course_details(connection, [section_id])[0]
    verb = '加選' if action == 'add' else '退選'

    lines = [
        f"{student['name']} 同學您好：",
        '',
        f'您已成功{verb}以下課程：',
        '',
        f"課碼：{course['section_code']}",
        f"課程：{course['title']}（{course['title_en']}）",
        f"學分：{course['credits']}",
        f"上課時間：{course['times'] or '未定'}",
        f"教室：{course['rooms'] or '未定'}",
        f"授課教師：{course['instructors'] or '未定'}",
    ]
    if action == 'add':
        lines.append(f"加選方式：{'授權碼加選' if by_auth_code else '一般加選'}")
    lines += ['', f'本學期目前共 {total} 學分。']
    if action == 'drop':
        lines.append('課程已放回待選清單，加退選期間可以再加選。')
    lines += [
        '若不是您本人操作，請盡快登入選課系統確認。',
        '',
        '國立臺灣科技大學選課系統（模擬）',
    ]

    connection.execute(
        '''
        insert into email_outbox (student_id, recipient, subject, body)
        values (%s, %s, %s, %s)
        ''',
        (student_id, student['email'],
         f"[選課系統] {verb}成功：{course['section_code']} {course['title']}", '\n'.join(lines)),
    )


# 某學期目前已選的總學分
def _term_credits(connection, student_id, term):
    row = connection.execute(
        '''
        select coalesce(sum(c.credit), 0) as total
        from enrollments as e
        join sections as sec on sec.section_id = e.section_id
        join courses as c on c.course_id = sec.course_id
        where e.student_id = %s and e.status = 'enrolled' and sec.term = %s
        ''',
        (student_id, term),
    ).fetchone()
    return row['total']


# 寫入選課紀錄 ( 加選、初選抽籤、必修預選共用 )
# 之前退選過就改回已選，否則新增
def _enroll(connection, student_id, section_id):
    connection.execute(
        '''
        insert into enrollments (student_id, section_id)
        values (%s, %s)
        on conflict (student_id, section_id) do update
        set status = 'enrolled', dropped_at = null, grade = null,
            enrolled_at = current_timestamp
        ''',
        (student_id, section_id),
    )


# 只有加退選階段可以加退選
def _check_phase(connection, student_id, term):
    row = connection.execute(
        'select phase from term_phases where student_id = %s and term = %s',
        (student_id, term),
    ).fetchone()
    if row is None or row['phase'] != 'add-drop':
        raise _Reject('wrong_phase', 'Courses can only be added or dropped during the add/drop period.')


# 不能重複選同一班、不能同時選同一門課的不同班
def _check_not_enrolled(connection, student_id, section_id, course_id, term):
    row = connection.execute(
        '''
        select sec.section_id, sec.section_code
        from enrollments as e
        join sections as sec on sec.section_id = e.section_id
        where e.student_id = %s
          and e.status = 'enrolled'
          and sec.course_id = %s
          and sec.term = %s
        ''',
        (student_id, course_id, term),
    ).fetchone()
    
    if row is None:     # 沒選過這門課
        return
    if row['section_id'] == section_id:
        raise _Reject('already_enrolled', 'You are already enrolled in this section.')
    raise _Reject('duplicate_course', f'You are already enrolled in another section ({row["section_code"]}) of this course.')


# 選課範圍
def _check_scope(scope, student_dept_code, course_dept_code):
    if scope == 'closed':
        raise _Reject('section_closed', 'This section is not open for online registration.')
    if scope == 'code_only':
        raise _Reject('code_required', 'This section requires an authorization code.')
    if scope == 'dept' and student_dept_code != course_dept_code:
        raise _Reject('dept_only', 'This section is restricted to students of the offering department.')


# 分班規則 ( 系所、年級、班級、座號餘數 )
# first_round=True：初選登記、抽籤用，「只在加退選有效」的規則不算 ( ex: 加退選才開放外系 )
def _check_eligible(connection, student_id, section_id, first_round=False):
    row = connection.execute(
        'select is_eligible(%s, %s, %s) as eligible',
        (student_id, section_id, first_round),
    ).fetchone()
    # is_eligible 回傳 true / false
    if not row['eligible']:
        raise _Reject('not_eligible', 'You do not meet the class restrictions of this section (department, year or student number).')


# 人數上限，capacity 為 null 表示不限
def _check_capacity(connection, section_id, capacity):
    if capacity is None:
        return
    row = connection.execute(
        '''
        select count(*) as enrolled
        from enrollments
        where section_id = %s and status = 'enrolled'
        ''',
        (section_id,),
    ).fetchone()
    if row['enrolled'] >= capacity:
        raise _Reject('section_full', f'This section is full (capacity {capacity}).')


# 衝堂: 上課時段與已選課程重疊
def _check_conflict(connection, student_id, section_id, term):
    rows = connection.execute(
        '''
        -- new: 要加選的班的時段，old: 已選課程的時段
        -- 同一天同一節 → 衝堂
        select distinct sec.section_code, c.title_en
        from schedules as new
        join schedules as old
          on old.day_of_week = new.day_of_week
         and old.period_code = new.period_code
        join enrollments as e on e.section_id = old.section_id
        join sections as sec on sec.section_id = old.section_id
        join courses as c on c.course_id = sec.course_id
        where new.section_id = %s
          and e.student_id = %s
          and e.status = 'enrolled'
          and sec.term = %s
        ''',
        (section_id, student_id, term),
    ).fetchall()

    # 列出所有衝堂的課
    if rows:
        names = ', '.join(f'{row["title_en"]} ({row["section_code"]})' for row in rows)
        raise _Reject('schedule_conflict', f'Schedule conflict with {names}.')


# 學分上限，回傳加選後的總學分
def _check_credits(connection, student_id, new_credit, term):
    row = connection.execute(
        '''
        select coalesce(sum(c.credit), 0) as total
        from enrollments as e
        join sections as sec on sec.section_id = e.section_id
        join courses as c on c.course_id = sec.course_id
        where e.student_id = %s
          and e.status = 'enrolled'
          and sec.term = %s
        ''',
        (student_id, term),
    ).fetchone()

    # 目前學分 + 這門課的學分
    total = row['total'] + new_credit
    if total > MAX_CREDITS:
        raise _Reject(
            'credit_limit',
            f'Credit limit is {MAX_CREDITS}. You have {row["total"]} credits; adding this course makes {total}.',
        )
    
    return total

# 使用授權碼，成功就標記為已使用
def _use_auth_code(connection, student_id, section_id, auth_code):
    row = connection.execute(
        '''
        select section_id, used_by
        from authorization_codes
        where code = %s
        for update
        ''',
        (auth_code,),
    ).fetchone()

    # 授權碼不存在，或不是這一班的
    if row is None or row['section_id'] != section_id:
        raise _Reject('invalid_code', 'Invalid authorization code for this section.')
    if row['used_by'] is not None:
        raise _Reject('code_used', 'This authorization code has already been used.')

    # 標記使用者與時間，之後就不能再用
    connection.execute(
        '''
        update authorization_codes
        set used_by = %s, used_at = current_timestamp
        where code = %s
        ''',
        (student_id, auth_code),
    )


# ----------------
# 退選
# ----------------
# dropped 並記錄時間
def drop_course(principal, section_id):
    error = _check_student(principal)
    if error:
        return error
    if not _valid_id(section_id):
        return Result(False, 'invalid_input', 'Invalid section ID.', None)

    # 死結或序列化衝突時重試，最多三次 ( 和 add_course 相同 )
    for _ in range(3):
        try:
            # 離開 with 時: 正常 → commit，有例外 → rollback
            with get_connection() as connection:
                _drop_course(connection, principal.user_id, section_id)
            return Result(True, 'ok', 'Course dropped.', None)

        except _Reject as e:        # 規則不通過
            return Result(False, e.code, e.msg, None)

        except (DeadlockDetected, SerializationFailure):         # 和別人同時操作造成死結，重試
            continue

        except (Error, KeyError, ValueError):        # 其他資料庫錯誤
            return Result(False, 'internal_error', 'Unable to drop the course.', None)

    return Result(False, 'retryable_conflict', 'Unable to drop the course after three attempts.', None)


def _drop_course(connection, user_id, section_id):
    # 鎖住學生：和加選、切換階段排隊，避免退選時階段剛好被切換
    # 鎖的順序和 add_course 相同 ( 先學生、再班級 )，不會互相卡住
    student = connection.execute(
        'select student_id from students where user_id = %s for update',
        (user_id,),
    ).fetchone()
    if student is None:
        raise _Reject('forbidden', 'A student profile is required.')

    # 共用鎖：讀學期時班級資料不會被改，但不擋別人同時讀
    section = connection.execute(
        'select term from sections where section_id = %s for share',
        (section_id,),
    ).fetchone()
    if section is None:
        raise _Reject('not_found', 'Section not found.')

    # 只有加退選階段可以退選
    _check_phase(connection, student['student_id'], section['term'])

    # 只更新 enrolled 的紀錄，已退選的不會被重複退選
    updated = connection.execute(
        '''
        update enrollments
        set status = 'dropped', dropped_at = current_timestamp
        where student_id = %s and section_id = %s and status = 'enrolled'
        returning section_id
        ''',
        (student['student_id'], section_id),
    ).fetchone()
    if updated is None:
        raise _Reject('not_enrolled', 'You are not enrolled in this section.')

    # 退選的課放回待選清單，之後想再加選比較方便
    connection.execute(
        'insert into wishlists (student_id, section_id) values (%s, %s) on conflict do nothing',
        (student['student_id'], section_id),
    )

    # 退選確認信：和加選一樣先放進 outbox，commit 之後才寄
    total = _term_credits(connection, student['student_id'], section['term'])
    _queue_course_email(connection, student['student_id'], section_id, 'drop', total)


# ----------------
# 試跑加選 / 退選 ( agent 用 )：跑一次和真的加退選完全一樣的檢查，最後一定 rollback，不會寫入任何東西
#   agent 先用這個產生預覽，學生在聊天視窗按「確認」才呼叫真正的 add_course / drop_course
# ----------------
def check_add_course(principal, section_id, auth_code=None):
    error = _check_student(principal)
    if error:
        return error
    if not _valid_id(section_id):
        return Result(False, 'invalid_input', 'Invalid section ID.', None)
    if auth_code is not None and (not isinstance(auth_code, str) or not 1 <= len(auth_code) <= 16):
        return Result(False, 'invalid_input', 'Invalid authorization code.', None)
    try:
        with get_connection() as connection:
            with connection.transaction(force_rollback=True):      # 一定 rollback
                total = _add_course(connection, principal.user_id, section_id, auth_code)
        return Result(True, 'ok', 'The course can be added.', Registration(section_id, total, 'enrolled'))
    except _Reject as e:
        return Result(False, e.code, e.msg, None)
    except (Error, KeyError, ValueError):
        return Result(False, 'internal_error', 'Unable to check the course.', None)


def check_drop_course(principal, section_id):
    error = _check_student(principal)
    if error:
        return error
    if not _valid_id(section_id):
        return Result(False, 'invalid_input', 'Invalid section ID.', None)
    try:
        with get_connection() as connection:
            with connection.transaction(force_rollback=True):      # 一定 rollback
                _drop_course(connection, principal.user_id, section_id)
                row = connection.execute('select term from sections where section_id = %s', (section_id,)).fetchone()
                student = _student_of(connection, principal.user_id)
                total = _term_credits(connection, student['student_id'], row['term'])
        return Result(True, 'ok', 'The course can be dropped.', Registration(section_id, total, 'dropped'))
    except _Reject as e:
        return Result(False, e.code, e.msg, None)
    except (Error, KeyError, ValueError):
        return Result(False, 'internal_error', 'Unable to check the course.', None)


# ----------------
# 選課階段 ( demo 用：每位學生自己切換，只會改到自己的資料 )
# first: 初選 → add-drop: 加退選 ( 切換時進行初選抽籤 )
# 只能往前切換；要回到初選用 reset_phase
# ----------------
PHASES = ('first', 'add-drop')

WIN_RATE = 0.9          # 初選中籤機率 ( demo 用，每位學生各自抽，不互相影響 )


# 查目前階段，沒有資料就當作初選
def get_phase(principal, term):
    error = _check_student(principal)
    if error:
        return error
    if not _valid_term(term):
        return Result(False, 'invalid_input', 'Invalid term.', None)

    try:
        with get_connection() as connection:
            # left join：學生沒有階段資料時也查得到人
            row = connection.execute(
                '''
                select s.student_id, tp.phase
                from students as s
                left join term_phases as tp
                       on tp.student_id = s.student_id and tp.term = %s
                where s.user_id = %s
                ''',
                (term, principal.user_id),
            ).fetchone()
    except (Error, KeyError, ValueError):
        return Result(False, 'internal_error', 'Unable to load the phase.', None)

    if row is None:
        return Result(False, 'forbidden', 'A student profile is required.', None)
    return Result(True, 'ok', 'Phase loaded.', row['phase'] or 'first')


# 切換階段 ( 只能往前：first → add-drop )
# 切到 add-drop 時抽籤，抽籤和切換在同一個 transaction，失敗就一起 rollback
# data: {'phase': 'add-drop', 'lottery': {'won': [...], 'lost': [...]}}
def set_phase(principal, term, phase):
    error = _check_student(principal)
    if error:
        return error
    if not _valid_term(term):
        return Result(False, 'invalid_input', 'Invalid term.', None)
    if phase not in PHASES:
        return Result(False, 'invalid_input', 'Phase must be first or add-drop.', None)

    # 死結或序列化衝突時重試，最多三次 ( 和 add_course 相同 )
    for _ in range(3):
        try:
            with get_connection() as connection:
                data = _set_phase(connection, principal.user_id, term, phase)

            message = f'Phase changed to {phase}.'
            if data['lottery'] is not None:
                message += f" Lottery: {len(data['lottery']['won'])} won, {len(data['lottery']['lost'])} lost."
            return Result(True, 'ok', message, data)

        except _Reject as e:        # 規則不通過
            return Result(False, e.code, e.msg, None)

        except (DeadlockDetected, SerializationFailure):         # 和別人同時操作造成死結，重試
            continue

        except (Error, KeyError, ValueError):        # 其他資料庫錯誤
            return Result(False, 'internal_error', 'Unable to change the phase.', None)

    return Result(False, 'retryable_conflict', 'Unable to change the phase after three attempts.', None)


def _set_phase(connection, user_id, term, phase):
    student = _lock_student(connection, user_id)
    current = _current_phase(connection, student['student_id'], term)

    # 已經在這個階段 → 不用做事
    if phase == current:
        return {'phase': phase, 'lottery': None}

    # 不能從加退選切回初選
    if phase == 'first':
        raise _Reject('invalid_input', 'Phases only move forward. Use reset to go back to the first round.')

    # first → add-drop：先抽籤再切換
    lottery = _run_lottery(connection, student['student_id'], student['dept_code'], term)
    _save_phase(connection, student['student_id'], term, phase)
    return {'phase': phase, 'lottery': lottery}


# 重置我的選課 ( 回到初選 )
# 清掉這學期的選課結果、志願結果改回待分發、用過的授權碼還回去，再重新預選必修
# 待選清單和志願本身保留，所以可以再抽一次
def reset_phase(principal, term):
    error = _check_student(principal)
    if error:
        return error
    if not _valid_term(term):
        return Result(False, 'invalid_input', 'Invalid term.', None)

    for _ in range(3):
        try:
            with get_connection() as connection:
                data = _reset_phase(connection, principal.user_id, term)
            return Result(True, 'ok',
                          f"Reset to the first round. {len(data['required'])} required courses pre-enrolled.", data)

        except _Reject as e:
            return Result(False, e.code, e.msg, None)

        except (DeadlockDetected, SerializationFailure):
            continue

        except (Error, KeyError, ValueError):
            return Result(False, 'internal_error', 'Unable to reset your registration.', None)

    return Result(False, 'retryable_conflict', 'Unable to reset after three attempts.', None)


def _reset_phase(connection, user_id, term):
    student_id = _lock_student(connection, user_id)['student_id']
    params = {'student_id': student_id, 'term': term}

    # 1. 這學期的選課紀錄全部刪除 ( 含加退選加的、退選過的 )
    connection.execute(
        '''
        delete from enrollments as e
        using sections as sec
        where sec.section_id = e.section_id
          and e.student_id = %(student_id)s
          and sec.term = %(term)s
        ''',
        params,
    )

    # 2. 抽籤時放回待選清單的未中選志願 → 從待選清單移除 ( 志願本身保留 )
    connection.execute(
        '''
        delete from wishlists as w
        using first_round_choices as ch, sections as sec
        where ch.student_id = w.student_id
          and ch.section_id = w.section_id
          and sec.section_id = w.section_id
          and w.student_id = %(student_id)s
          and sec.term = %(term)s
        ''',
        params,
    )

    # 3. 志願結果改回待分發
    connection.execute(
        '''
        update first_round_choices as ch
        set result = 'pending'
        from sections as sec
        where sec.section_id = ch.section_id
          and ch.student_id = %(student_id)s
          and sec.term = %(term)s
        ''',
        params,
    )

    # 4. 自己用過的授權碼還回去，可以再用一次
    connection.execute(
        '''
        update authorization_codes as a
        set used_by = null, used_at = null
        from sections as sec
        where sec.section_id = a.section_id
          and a.used_by = %(student_id)s
          and sec.term = %(term)s
        ''',
        params,
    )

    # 5. 重新預選必修，回到初選
    required = preenroll_required(connection, student_id, term)
    _save_phase(connection, student_id, term, 'first')
    return {'phase': 'first', 'required': required}


# ----------------
# 初選抽籤
# 依志願序一門一門抽：90% 中籤，中籤後還要通過選課規則才算選上
# 不檢查人數上限：每位學生各自抽，不會因為別人先抽中而額滿 ( demo 用 )
# 回傳 {'won': [課程...], 'lost': [課程 + reason...]}
# ----------------
def _run_lottery(connection, student_id, student_dept_code, term):
    choices = connection.execute(
        '''
        select ch.section_id, sec.course_id, sec.section_code, sec.enroll_scope,
               c.title, c.title_en, c.credit, d.dept_code
        from first_round_choices as ch
        join sections as sec on sec.section_id = ch.section_id
        join courses as c on c.course_id = sec.course_id
        join departments as d on d.dept_id = c.dept_id
        where ch.student_id = %s
          and sec.term = %s
        order by ch.priority
        ''',
        (student_id, term),
    ).fetchall()

    won, lost = [], []
    for choice in choices:
        section_id = choice['section_id']
        course = {
            'section_id': section_id,
            'section_code': choice['section_code'],
            'title': choice['title'],
            'title_en': choice['title_en'],
        }
        try:
            if random.random() >= WIN_RATE:
                raise _Reject('not_drawn', 'Not drawn in the lottery.')
            # 中籤 → 跟加選一樣檢查規則 ( 人數上限除外 )
            _check_scope(choice['enroll_scope'], student_dept_code, choice['dept_code'])
            _check_eligible(connection, student_id, section_id, first_round=True)
            _check_not_enrolled(connection, student_id, section_id, choice['course_id'], term)
            _check_conflict(connection, student_id, section_id, term)
            _check_credits(connection, student_id, choice['credit'], term)

        except _Reject as e:
            # 未中選 → 結果記為 failed，放回待選清單，加退選時可以直接加選
            _set_choice_result(connection, student_id, section_id, 'failed')
            connection.execute(
                '''
                insert into wishlists (student_id, section_id)
                values (%s, %s)
                on conflict do nothing
                ''',
                (student_id, section_id),
            )
            lost.append({**course, 'reason': e.code})
            continue

        # 選上
        _enroll(connection, student_id, section_id)
        _set_choice_result(connection, student_id, section_id, 'success')
        won.append(course)

    return {'won': won, 'lost': lost}


def _set_choice_result(connection, student_id, section_id, result):
    connection.execute(
        'update first_round_choices set result = %s where student_id = %s and section_id = %s',
        (result, student_id, section_id),
    )


# ----------------
# 必修預選
# 系上幫學生先選好本系開的必修課：
#   符合可選班級 ( is_eligible ) 的班「只有一班」才預選；
#   有多班符合 ( ex: 物理(上) 006 / 008 / 010 ) 沒辦法決定，留給學生初選自己選
# 「不開放電腦選課」只限制學生自己選，預選不受影響；衝堂、18 學分仍然要檢查
# seed.py 匯入資料、reset_phase 重置時呼叫 ( 不檢查登入，由呼叫的人負責 )
# connection 傳 psycopg 的 connection 或 cursor 都可以
# 回傳預選的課程 list
# ----------------
def preenroll_required(connection, student_id, term):
    rows = connection.execute(
        '''
        select sec.section_id, sec.course_id, sec.section_code,
               c.title, c.title_en, c.credit
        from students as s
        join departments as d on d.dept_code = s.dept_code
        join courses as c on c.dept_id = d.dept_id and c.is_required
        join sections as sec on sec.course_id = c.course_id and sec.term = %(term)s
        where s.student_id = %(student_id)s
          and is_eligible(s.student_id, sec.section_id)
          -- 同一門課符合的班只有這一班
          and (
              select count(*)
              from sections as other
              where other.course_id = c.course_id
                and other.term = %(term)s
                and is_eligible(s.student_id, other.section_id)
          ) = 1
        order by c.course_code
        ''',
        {'student_id': student_id, 'term': term},
    ).fetchall()

    added = []
    for row in rows:
        try:
            _check_not_enrolled(connection, student_id, row['section_id'], row['course_id'], term)
            _check_conflict(connection, student_id, row['section_id'], term)
            _check_credits(connection, student_id, row['credit'], term)
        except _Reject:
            continue        # 衝堂或超過學分就不預選
        _enroll(connection, student_id, row['section_id'])
        added.append({
            'section_id': row['section_id'],
            'section_code': row['section_code'],
            'title': row['title'],
            'title_en': row['title_en'],
        })
    return added


# ----------------
# 階段用的小函式
# ----------------

# 鎖住學生 ( 和加退選排隊 )，回傳 student_id、dept_code
def _lock_student(connection, user_id):
    student = connection.execute(
        'select student_id, dept_code from students where user_id = %s for update',
        (user_id,),
    ).fetchone()
    if student is None:
        raise _Reject('forbidden', 'A student profile is required.')
    return student


# 目前階段，沒有資料就當作初選
def _current_phase(connection, student_id, term):
    row = connection.execute(
        'select phase from term_phases where student_id = %s and term = %s',
        (student_id, term),
    ).fetchone()
    return row['phase'] if row else 'first'


# 主鍵是 (student_id, term)：有資料就更新，沒有就新增
# excluded.phase = 這次想插入的值
def _save_phase(connection, student_id, term, phase):
    connection.execute(
        '''
        insert into term_phases (student_id, term, phase)
        values (%s, %s, %s)
        on conflict (student_id, term) do update
        set phase = excluded.phase, updated_at = current_timestamp
        ''',
        (student_id, term, phase),
    )


# =====================================================================
# 以下給網頁用：待選清單、初選志願、選課清單 ( 功課表 )
# 回傳 dict，欄位比 CourseSection 多 ( 教師、節次文字、教室、可選班級 )
# =====================================================================

MAX_CHOICES = 20        # 初選志願最多 20 個 ( schema: priority between 1 and 20 )

# 不能加入待選清單時的訊息 ( _blocked_reasons 的原因 code → 英文訊息 )
BLOCKED_MESSAGES = {
    'already_enrolled': 'You are already enrolled in this section.',
    'duplicate_course': 'You are already enrolled in another section of this course.',
    'section_closed': 'This section is not open for online registration.',
    'code_required': 'This section requires an authorization code.',
    'dept_only': 'This section is restricted to students of the offering department.',
    'not_eligible': 'You do not meet the class restrictions of this section (department, year or student number).',
}

DAY_LETTERS = 'MTWRFSU'  # day_of_week 1 ~ 7 → M T W R F S U


# ----------------
# 共用：一次查多個班級的明細，依傳入的 section_ids 順序回傳
# ----------------
def _course_details(connection, section_ids):
    if not section_ids:
        return []
    rows = connection.execute(
        '''
        select sec.section_id, sec.section_code, sec.term,
               c.title, c.title_en, c.credit as credits, c.is_required,
               sec.capacity, sec.enroll_scope, sec.note,
               d.class_name as dept_name,
               -- 已選人數
               (select count(*) from enrollments as e
                where e.section_id = sec.section_id and e.status = 'enrolled') as enrolled_count,
               -- 授課教師 ex: 王祥、李四
               (select string_agg(i.name, '、' order by i.name)
                from section_instructors as si
                join instructors as i on i.instructor_id = si.instructor_id
                where si.section_id = sec.section_id) as instructors,
               -- 上課節次 ex: M3 M4 W2 ( 依星期、節次排序 )
               (select string_agg(substr(%s, m.day_of_week, 1) || m.period_code, ' '
                                  order by m.day_of_week, p.sort_order)
                from schedules as m
                join periods as p on p.period_code = m.period_code
                where m.section_id = sec.section_id) as times,
               -- 教室 ex: TR-313
               (select string_agg(distinct m.room, '、')
                from schedules as m
                where m.section_id = sec.section_id) as rooms,
               -- 可選班級 ex: 四資工系二甲
               (select string_agg(r.label, '、' order by r.rule_id)
                from section_eligible_classes as r
                where r.section_id = sec.section_id) as eligible_classes
        from sections as sec
        join courses as c on c.course_id = sec.course_id
        join departments as d on d.dept_id = c.dept_id
        where sec.section_id = any(%s)
        ''',
        (DAY_LETTERS, list(section_ids)),
    ).fetchall()
    by_id = {row['section_id']: dict(row) for row in rows}
    return [by_id[i] for i in section_ids if i in by_id]


# 這位學生不能選的原因：{section_id: 原因 code}，可以選的不會出現在結果裡
# 原因和加選、登記志願的檢查一致：已選上、同課程已選其他班、不開放、需授權碼、限本系、不符合可選班級
def _blocked_reasons(connection, student_id, section_ids):
    if not section_ids:
        return {}
    rows = connection.execute(
        '''
        select sec.section_id,
               case
                   when exists (select 1 from enrollments as e
                                where e.student_id = s.student_id and e.section_id = sec.section_id
                                  and e.status = 'enrolled') then 'already_enrolled'
                   when exists (select 1 from enrollments as e
                                join sections as other on other.section_id = e.section_id
                                where e.student_id = s.student_id and e.status = 'enrolled'
                                  and other.course_id = sec.course_id and other.term = sec.term) then 'duplicate_course'
                   when sec.enroll_scope = 'closed' then 'section_closed'
                   when sec.enroll_scope = 'code_only' then 'code_required'
                   when sec.enroll_scope = 'dept' and d.dept_code <> s.dept_code then 'dept_only'
                   -- 分班規則依這位學生目前的階段 ( 初選時「加退選才開放外系」的規則不算 )
                   when not is_eligible(s.student_id, sec.section_id,
                                        coalesce((select tp.phase from term_phases as tp
                                       where tp.student_id = s.student_id and tp.term = sec.term), 'first') = 'first') then 'not_eligible'
               end as reason
        from sections as sec
        join courses as c on c.course_id = sec.course_id
        join departments as d on d.dept_id = c.dept_id
        cross join students as s
        where s.student_id = %s
          and sec.section_id = any(%s)
        ''',
        (student_id, list(section_ids)),
    ).fetchall()
    return {row['section_id']: row['reason'] for row in rows if row['reason']}


# 在課程明細加上 blocked 欄位 ( None: 可以選 )
def _with_blocked(connection, student_id, details):
    reasons = _blocked_reasons(connection, student_id, [d['section_id'] for d in details])
    for detail in details:
        detail['blocked'] = reasons.get(detail['section_id'])
    return details


# 讀取用：開連線、執行 work(connection)，錯誤統一回傳 internal_error
def _read(work, failure):
    try:
        with get_connection() as connection:
            return work(connection)
    except _Reject as e:
        return Result(False, e.code, e.msg, None)
    except (Error, KeyError, ValueError):
        return Result(False, 'internal_error', failure, None)


# 修改用：和 add_course 一樣，死結時重試三次
# work(connection) 回傳 Result；正常離開 with → commit，丟出 _Reject → rollback
def _write(work, failure):
    for _ in range(3):
        try:
            with get_connection() as connection:
                return work(connection)
        except _Reject as e:
            return Result(False, e.code, e.msg, None)
        except (DeadlockDetected, SerializationFailure):
            continue
        except (Error, KeyError, ValueError):
            return Result(False, 'internal_error', failure, None)
    return Result(False, 'retryable_conflict', failure + ' Please try again.', None)


# 查學生 ( 不鎖 )
def _student_of(connection, user_id):
    student = connection.execute(
        'select student_id, dept_code from students where user_id = %s',
        (user_id,),
    ).fetchone()
    if student is None:
        raise _Reject('forbidden', 'A student profile is required.')
    return student


# 查班級 ( 學期、課程、選課範圍、開課系所 )
def _section_info(connection, section_id):
    section = connection.execute(
        '''
        select sec.section_id, sec.section_code, sec.course_id, sec.term, sec.enroll_scope,
               c.title, d.dept_code
        from sections as sec
        join courses as c on c.course_id = sec.course_id
        join departments as d on d.dept_id = c.dept_id
        where sec.section_id = %s
        ''',
        (section_id,),
    ).fetchone()
    if section is None:
        raise _Reject('not_found', 'Section not found.')
    return section


# 只有初選階段可以登記、修改志願
def _require_first_phase(connection, student_id, term):
    if _current_phase(connection, student_id, term) != 'first':
        raise _Reject('wrong_phase', 'First-round choices can only be changed during the first round.')


# ----------------
# 待選清單 ( 任何階段都可以加入、移除 )
# ----------------
def list_wishlist(principal, term):
    error = _check_student(principal)
    if error:
        return error
    if not _valid_term(term):
        return Result(False, 'invalid_input', 'Invalid term.', None)

    def work(connection):
        student = _student_of(connection, principal.user_id)
        rows = connection.execute(
            '''
            select w.section_id
            from wishlists as w
            join sections as sec on sec.section_id = w.section_id
            where w.student_id = %s and sec.term = %s
            order by w.added_at, sec.section_code
            ''',
            (student['student_id'], term),
        ).fetchall()
        details = _course_details(connection, [r['section_id'] for r in rows])
        return Result(True, 'ok', 'Wishlist loaded.', _with_blocked(connection, student['student_id'], details))

    return _read(work, 'Unable to load your wishlist.')


def add_to_wishlist(principal, section_id):
    error = _check_student(principal)
    if error:
        return error
    if not _valid_id(section_id):
        return Result(False, 'invalid_input', 'Invalid section ID.', None)

    def work(connection):
        student_id = _lock_student(connection, principal.user_id)['student_id']
        section = _section_info(connection, section_id)

        # 已經在志願裡就不用再放待選
        in_choices = connection.execute(
            'select 1 from first_round_choices where student_id = %s and section_id = %s',
            (student_id, section_id),
        ).fetchone()
        if in_choices:
            raise _Reject('already_in_list', 'This section is already in your first-round choices.')

        # 不能選的課不放進待選清單 ( 原因和加選、登記志願的檢查一致 )
        reason = _blocked_reasons(connection, student_id, [section_id]).get(section_id)
        if reason:
            raise _Reject(reason, BLOCKED_MESSAGES[reason])

        inserted = connection.execute(
            '''
            insert into wishlists (student_id, section_id)
            values (%s, %s)
            on conflict do nothing
            returning section_id
            ''',
            (student_id, section_id),
        ).fetchone()
        if inserted is None:
            raise _Reject('already_in_list', 'This section is already in your wishlist.')
        return Result(True, 'ok', f"Added {section['section_code']} to your wishlist.", None)

    return _write(work, 'Unable to update your wishlist.')


def remove_from_wishlist(principal, section_id):
    error = _check_student(principal)
    if error:
        return error
    if not _valid_id(section_id):
        return Result(False, 'invalid_input', 'Invalid section ID.', None)

    def work(connection):
        student_id = _lock_student(connection, principal.user_id)['student_id']
        deleted = connection.execute(
            'delete from wishlists where student_id = %s and section_id = %s returning section_id',
            (student_id, section_id),
        ).fetchone()
        if deleted is None:
            raise _Reject('not_found', 'This section is not in your wishlist.')
        return Result(True, 'ok', 'Removed from your wishlist.', None)

    return _write(work, 'Unable to update your wishlist.')


# ----------------
# 初選志願 ( 只有初選階段可以修改 )
# 志願序 priority 從 1 開始連號；初選頁直接輸入課碼登記，取消時放回待選清單 ( 加退選頁看得到 )
# ----------------
def list_choices(principal, term):
    error = _check_student(principal)
    if error:
        return error
    if not _valid_term(term):
        return Result(False, 'invalid_input', 'Invalid term.', None)

    def work(connection):
        student = _student_of(connection, principal.user_id)
        rows = connection.execute(
            '''
            select ch.section_id, ch.priority, ch.result
            from first_round_choices as ch
            join sections as sec on sec.section_id = ch.section_id
            where ch.student_id = %s and sec.term = %s
            order by ch.priority
            ''',
            (student['student_id'], term),
        ).fetchall()
        details = _course_details(connection, [r['section_id'] for r in rows])
        # 加上志願序和抽籤結果 ( pending / success / failed )
        for detail, row in zip(details, rows):
            detail['priority'] = row['priority']
            detail['result'] = row['result']
        return Result(True, 'ok', 'Choices loaded.', details)

    return _read(work, 'Unable to load your choices.')


def add_choice(principal, section_id):
    error = _check_student(principal)
    if error:
        return error
    if not _valid_id(section_id):
        return Result(False, 'invalid_input', 'Invalid section ID.', None)

    def work(connection):
        student = _lock_student(connection, principal.user_id)
        student_id = student['student_id']
        section = _section_info(connection, section_id)
        term = section['term']
        _require_first_phase(connection, student_id, term)

        # 已經登記過這一班
        exists = connection.execute(
            'select 1 from first_round_choices where student_id = %s and section_id = %s',
            (student_id, section_id),
        ).fetchone()
        if exists:
            raise _Reject('already_in_list', 'This section is already in your choices.')

        # 選課範圍、分班規則 ( 不符合的登記了也抽不到，先擋下來 )
        _check_scope(section['enroll_scope'], student['dept_code'], section['dept_code'])
        _check_eligible(connection, student_id, section_id, first_round=True)

        # 已經選上同一門課 ( ex: 必修預選 )
        _check_not_enrolled(connection, student_id, section_id, section['course_id'], term)

        # 同一門課的其他班已經在志願裡
        same_course = connection.execute(
            '''
            select sec.section_code
            from first_round_choices as ch
            join sections as sec on sec.section_id = ch.section_id
            where ch.student_id = %s and sec.course_id = %s and sec.term = %s
            ''',
            (student_id, section['course_id'], term),
        ).fetchone()
        if same_course:
            raise _Reject('duplicate_course',
                          f"Another section ({same_course['section_code']}) of this course is already in your choices.")

        # 排在最後一個志願
        count = connection.execute(
            'select count(*) as n from first_round_choices where student_id = %s',
            (student_id,),
        ).fetchone()['n']
        if count >= MAX_CHOICES:
            raise _Reject('invalid_input', f'You can register at most {MAX_CHOICES} choices.')

        connection.execute(
            'insert into first_round_choices (student_id, section_id, priority) values (%s, %s, %s)',
            (student_id, section_id, count + 1),
        )
        # 從待選清單移走
        connection.execute(
            'delete from wishlists where student_id = %s and section_id = %s',
            (student_id, section_id),
        )
        return Result(True, 'ok', f"Registered {section['section_code']} as choice {count + 1}.",
                      {'section_id': section_id, 'priority': count + 1})

    return _write(work, 'Unable to register the choice.')


def remove_choice(principal, section_id):
    error = _check_student(principal)
    if error:
        return error
    if not _valid_id(section_id):
        return Result(False, 'invalid_input', 'Invalid section ID.', None)

    def work(connection):
        student_id = _lock_student(connection, principal.user_id)['student_id']
        section = _section_info(connection, section_id)
        _require_first_phase(connection, student_id, section['term'])

        deleted = connection.execute(
            '''
            delete from first_round_choices
            where student_id = %s and section_id = %s
            returning priority
            ''',
            (student_id, section_id),
        ).fetchone()
        if deleted is None:
            raise _Reject('not_found', 'This section is not in your choices.')

        # 後面的志願往前補 ( priority 的 unique 是 deferrable，commit 時才檢查 )
        connection.execute(
            'update first_round_choices set priority = priority - 1 where student_id = %s and priority > %s',
            (student_id, deleted['priority']),
        )
        # 放回待選清單：不小心按錯取消，加退選時還可以直接加選
        connection.execute(
            'insert into wishlists (student_id, section_id) values (%s, %s) on conflict do nothing',
            (student_id, section_id),
        )
        return Result(True, 'ok', 'Choice removed and returned to your wishlist.', None)

    return _write(work, 'Unable to remove the choice.')


# 調整志願序：direction = 'up' ( 往前 ) / 'down' ( 往後 )，和相鄰的志願交換
def move_choice(principal, section_id, direction):
    error = _check_student(principal)
    if error:
        return error
    if not _valid_id(section_id) or direction not in ('up', 'down'):
        return Result(False, 'invalid_input', 'Invalid section ID or direction.', None)

    def work(connection):
        student_id = _lock_student(connection, principal.user_id)['student_id']
        section = _section_info(connection, section_id)
        _require_first_phase(connection, student_id, section['term'])

        row = connection.execute(
            'select priority from first_round_choices where student_id = %s and section_id = %s',
            (student_id, section_id),
        ).fetchone()
        if row is None:
            raise _Reject('not_found', 'This section is not in your choices.')

        current = row['priority']
        target = current - 1 if direction == 'up' else current + 1

        # 先確認相鄰的志願存在 ( 已經是第一個或最後一個就不能再移 )
        neighbor = connection.execute(
            'select 1 from first_round_choices where student_id = %s and priority = %s',
            (student_id, target),
        ).fetchone()
        if neighbor is None:
            raise _Reject('invalid_input', 'This choice cannot move further.')

        # 兩個志願交換順序
        connection.execute(
            '''
            update first_round_choices
            set priority = case when priority = %(current)s then %(target)s else %(current)s end
            where student_id = %(student_id)s and priority in (%(current)s, %(target)s)
            ''',
            {'student_id': student_id, 'current': current, 'target': target},
        )
        return Result(True, 'ok', 'Choice order updated.', None)

    return _write(work, 'Unable to reorder the choices.')


# ----------------
# 選課清單 ( 功課表用 )：已選上的課 + 總學分 + 節次時間
# ----------------
def list_course_table(principal, term):
    error = _check_student(principal)
    if error:
        return error
    if not _valid_term(term):
        return Result(False, 'invalid_input', 'Invalid term.', None)

    def work(connection):
        student = _student_of(connection, principal.user_id)
        rows = connection.execute(
            '''
            select e.section_id
            from enrollments as e
            join sections as sec on sec.section_id = e.section_id
            where e.student_id = %s and e.status = 'enrolled' and sec.term = %s
            order by sec.section_code
            ''',
            (student['student_id'], term),
        ).fetchall()
        courses = _course_details(connection, [r['section_id'] for r in rows])
        periods = connection.execute(
            'select period_code, start_time, end_time from periods order by sort_order'
        ).fetchall()
        return Result(True, 'ok', 'Course table loaded.', {
            'courses': courses,
            'total_credits': sum(c['credits'] for c in courses),        # 只算已選上的
            'registered': _registered_choices(connection, student['student_id'], term),
            'periods': [dict(p) for p in periods],
        })

    return _read(work, 'Unable to load your course table.')


# 初選登記、還沒抽籤的志願 ( 選課清單顯示用，不算進總學分 )
# 抽籤後中選的會變成 enrollments，未中選的不顯示
def _registered_choices(connection, student_id, term):
    rows = connection.execute(
        '''
        select ch.section_id, ch.priority
        from first_round_choices as ch
        join sections as sec on sec.section_id = ch.section_id
        where ch.student_id = %s and sec.term = %s and ch.result = 'pending'
        order by ch.priority
        ''',
        (student_id, term),
    ).fetchall()
    details = _course_details(connection, [r['section_id'] for r in rows])
    for detail, row in zip(details, rows):
        detail['priority'] = row['priority']
    return details


# ----------------
# 我能選的課 ( agent 用 )：這位學生符合選課範圍、可選班級，而且還沒選同一門課的班
#   只看這位學生能選的，最多 20 班 ( 不是列出整個資料庫 )
#   status: available 可以加選 / full 已額滿 / conflict 衝堂 / credit_limit 超過學分
# data: {'phase', 'total_credits', 'credit_limit', 'sections': [...]}
# ----------------
def list_available_courses(principal, term):
    error = _check_student(principal)
    if error:
        return error
    if not _valid_term(term):
        return Result(False, 'invalid_input', 'Invalid term.', None)

    def work(connection):
        student = _student_of(connection, principal.user_id)
        student_id = student['student_id']
        rows = connection.execute(
            '''
            select sec.section_id
            from sections as sec
            join courses as c on c.course_id = sec.course_id
            join departments as d on d.dept_id = c.dept_id
            join students as s on s.student_id = %(student)s
            where sec.term = %(term)s
              and (sec.enroll_scope = 'open' or (sec.enroll_scope = 'dept' and d.dept_code = s.dept_code))
              -- 分班規則依目前階段 ( 初選時「加退選才開放外系」的規則不算 )
              and is_eligible(s.student_id, sec.section_id,
                              coalesce((select tp.phase from term_phases as tp
                                        where tp.student_id = s.student_id and tp.term = sec.term), 'first') = 'first')
              -- 還沒選這門課 ( 任何一班 )
              and not exists (
                  select 1 from enrollments as e
                  join sections as other on other.section_id = e.section_id
                  where e.student_id = s.student_id and e.status = 'enrolled'
                    and other.course_id = sec.course_id and other.term = sec.term)
            order by sec.section_code
            limit %(limit)s
            ''',
            {'student': student_id, 'term': term, 'limit': SEARCH_LIMIT},
        ).fetchall()
        section_ids = [r['section_id'] for r in rows]
        courses = _course_details(connection, section_ids)

        # 和已選課程衝堂的班：section_id → 衝堂的課碼
        conflicts = {}
        for r in connection.execute(
            '''
            select distinct new.section_id, sec.section_code
            from schedules as new
            join schedules as old
              on old.day_of_week = new.day_of_week and old.period_code = new.period_code
            join enrollments as e on e.section_id = old.section_id
            join sections as sec on sec.section_id = old.section_id
            where new.section_id = any(%s) and e.student_id = %s
              and e.status = 'enrolled' and sec.term = %s
            ''',
            (section_ids, student_id, term),
        ).fetchall():
            conflicts.setdefault(r['section_id'], []).append(r['section_code'])

        total = _term_credits(connection, student_id, term)
        for c in courses:
            if c['capacity'] and c['enrolled_count'] >= c['capacity']:
                c['status'] = 'full'
            elif c['section_id'] in conflicts:
                c['status'] = 'conflict'
            elif total + c['credits'] > MAX_CREDITS:
                c['status'] = 'credit_limit'
            else:
                c['status'] = 'available'
            c['conflicts_with'] = conflicts.get(c['section_id'], [])

        return Result(True, 'ok', 'Available courses loaded.', {
            'phase': _current_phase(connection, student_id, term),
            'total_credits': total,
            'credit_limit': MAX_CREDITS,
            'sections': courses,
        })

    return _read(work, 'Unable to load available courses.')


# ----------------
# 郵寄選課清單：組出信件內容 ( 收件人、主旨、內文 )，實際寄信在 app.py 的 POST /course-table/email
# 收件人一律用資料庫裡登入學生本人的 email，不接受前端或 LLM 指定，避免被拿來寄給任意的人
# data: {'to': ..., 'subject': ..., 'body': ...}
# ----------------
def build_course_table_email(principal, term):
    error = _check_student(principal)
    if error:
        return error
    if not _valid_term(term):
        return Result(False, 'invalid_input', 'Invalid term.', None)

    def work(connection):
        student = connection.execute(
            'select student_id, student_number, name, email from students where user_id = %s',
            (principal.user_id,),
        ).fetchone()
        if student is None:
            raise _Reject('forbidden', 'A student profile is required.')

        rows = connection.execute(
            '''
            select e.section_id
            from enrollments as e
            join sections as sec on sec.section_id = e.section_id
            where e.student_id = %s and e.status = 'enrolled' and sec.term = %s
            order by sec.section_code
            ''',
            (student['student_id'], term),
        ).fetchall()
        courses = _course_details(connection, [r['section_id'] for r in rows])
        total = sum(c['credits'] for c in courses)
        registered = _registered_choices(connection, student['student_id'], term)

        # 1151 → 115 學年度第 1 學期
        term_text = f'{term[:3]} 學年度第 {term[3]} 學期'
        lines = [
            f"{student['name']} 同學您好：",
            '',
            f'以下是您 {term_text} 的選課清單，共 {len(courses)} 門、{total} 學分：',
            '',
        ]
        for c in courses:
            lines.append(f"{c['section_code']}  {c['title']}（{c['credits']} 學分）  {c['times'] or ''}  {c['rooms'] or ''}")
        if not courses:
            lines.append('（目前沒有選上任何課程）')
        if registered:
            lines += ['', f'初選登記（待抽籤，共 {len(registered)} 門、{sum(c["credits"] for c in registered)} 學分，不算進總學分）：', '']
            for c in registered:
                lines.append(f"志願 {c['priority']}  {c['section_code']}  {c['title']}（{c['credits']} 學分）  {c['times'] or ''}  {c['rooms'] or ''}")
        lines += ['', '國立臺灣科技大學選課系統（模擬）']

        return Result(True, 'ok', 'Email prepared.', {
            'to': student['email'],
            'subject': f"[選課系統] {student['student_number']} {term_text}選課清單",
            'body': '\n'.join(lines),
        })

    return _read(work, 'Unable to prepare the email.')
