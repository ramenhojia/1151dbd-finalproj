# auth_service.py
# 登入驗證、查登入者資料 ( 不屬於學生或老師功能，獨立一個檔案 )

from psycopg import Error
from werkzeug.security import check_password_hash

from backend.service_contracts import Principal, Result
from database.db_connection import get_connection


# ----------------
# 登入
# ----------------
# 帳號密碼正確 → Result.data 是 Principal ( user_id, role )
# 帳號不存在、密碼錯誤都回傳同一個訊息，避免被試出哪些帳號存在
def authenticate(username, password):
    if not isinstance(username, str) or not isinstance(password, str):
        return Result(False, 'invalid_input', 'Username and password are required.', None)
    username = username.strip()
    if not 1 <= len(username) <= 50 or not 1 <= len(password) <= 100 or '\0' in username:
        return Result(False, 'invalid_input', 'Username and password are required.', None)

    try:
        with get_connection() as connection:
            # 不分大小寫：學號 b11415001 / B11415001 都可以，老師帳號 teacher1 也不受影響
            user = connection.execute(
                'select user_id, password, role from users where lower(username) = lower(%s)',
                (username,),
            ).fetchone()
    except (Error, KeyError, ValueError):
        return Result(False, 'internal_error', 'Unable to log in right now.', None)

    # 密碼存的是 werkzeug 的 hash，用 check_password_hash 比對
    try:
        valid = user is not None and check_password_hash(user['password'], password)
    except (TypeError, ValueError):      # 資料庫裡的 hash 格式錯誤
        valid = False
    if not valid:
        return Result(False, 'unauthenticated', 'Incorrect username or password.', None)

    return Result(True, 'ok', 'Logged in.', Principal(user['user_id'], user['role']))


# ----------------
# 登入者資料 ( 網頁右上角顯示姓名、學號、系所 )
# ----------------
# 學生、老師分別存在 students / instructors，用 left join 一次查
def get_profile(principal):
    if not isinstance(principal, Principal) or type(principal.user_id) is not int:
        return Result(False, 'unauthenticated', 'Authentication is required.', None)

    try:
        with get_connection() as connection:
            row = connection.execute(
                '''
                select u.username, u.role,
                       coalesce(s.name, i.name) as name,
                       coalesce(s.email, i.email) as email,
                       s.student_id, s.student_number, s.entry_year, s.class_no,
                       i.instructor_id,
                       d.name as dept_name, d.name_en as dept_name_en
                from users as u
                left join students as s on s.user_id = u.user_id
                left join instructors as i on i.user_id = u.user_id
                -- 學生用學號的系所代碼對應系所，老師用 dept_id
                left join departments as d
                       on d.dept_code = s.dept_code or d.dept_id = i.dept_id
                where u.user_id = %s
                ''',
                (principal.user_id,),
            ).fetchone()
    except (Error, KeyError, ValueError):
        return Result(False, 'internal_error', 'Unable to load your profile.', None)

    # 帳號已被刪除 ( session 還在 )
    if row is None:
        return Result(False, 'unauthenticated', 'Authentication is required.', None)
    return Result(True, 'ok', 'Profile loaded.', dict(row))
