# student_service.py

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
                where sec.term = %(term)s
                  and (sec.section_code ilike %(pattern)s
                       or c.title ilike %(pattern)s
                       or c.title_en ilike %(pattern)s)
                order by sec.section_code, m.day_of_week, p.sort_order
                ''',

                {'term': term, 'pattern': pattern},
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

    # 之前退選過就改回已選，否則新增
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
    return total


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
def _check_eligible(connection, student_id, section_id):
    row = connection.execute(
        'select is_eligible(%s, %s) as eligible',
        (student_id, section_id),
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


# ----------------
# 選課階段 ( demo 用：每位學生自己切換 )
# first: 初選  add-drop: 加退選
# ----------------
PHASES = ('first', 'add-drop')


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


# 切換階段
# TODO: 切到 add-drop 時進行初選抽籤 ( first_round_choices → enrollments )
def set_phase(principal, term, phase):
    error = _check_student(principal)
    if error:
        return error
    if not _valid_term(term):
        return Result(False, 'invalid_input', 'Invalid term.', None)
    if phase not in PHASES:
        return Result(False, 'invalid_input', 'Phase must be first or add-drop.', None)

    try:
        with get_connection() as connection:
            # 和加退選一樣，先鎖學生，避免切換時同時在加選
            student = connection.execute(
                'select student_id from students where user_id = %s for update',
                (principal.user_id,),
            ).fetchone()
            if student is None:
                return Result(False, 'forbidden', 'A student profile is required.', None)

            # 主鍵是 (student_id, term)：有資料就更新，沒有就新增
            # excluded.phase = 這次想插入的值
            connection.execute(
                '''
                insert into term_phases (student_id, term, phase)
                values (%s, %s, %s)
                on conflict (student_id, term) do update
                set phase = excluded.phase, updated_at = current_timestamp
                ''',
                (student['student_id'], term, phase),
            )
    except (Error, KeyError, ValueError):
        return Result(False, 'internal_error', 'Unable to change the phase.', None)

    return Result(True, 'ok', f'Phase changed to {phase}.', phase)