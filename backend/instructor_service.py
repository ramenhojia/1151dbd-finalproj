import re
import secrets
from decimal import Decimal

from psycopg import Error
from psycopg.errors import DeadlockDetected, SerializationFailure

from backend.service_contracts import (
    CourseSection,
    MeetingSchedule,
    Principal,
    Result,
    RosterStatusFilter,
    RosterStudent,
)
from database.db_connection import get_connection


def list_my_sections(principal: Principal, term: str) -> Result[list[CourseSection]]:
    if (
        not isinstance(principal, Principal)
        or type(principal.user_id) is not int
        or not 1 <= principal.user_id <= 2_147_483_647
    ):
        return Result(False, "unauthenticated", "Authentication is required.", None)
    if principal.role != "instructor":
        return Result(False, "forbidden", "Instructor access is required.", None)
    if not isinstance(term, str) or not 1 <= len(term) <= 20 or "\0" in term:
        return Result(False, "invalid_input", "Invalid term.", None)

    try:
        with get_connection() as connection:
            # 一班可有多位老師（section_instructors）；上課時間在 periods 表。
            # 查不到老師 → 0 列（forbidden）；老師沒有開課 → 1 列且 section_id 為 null（空清單）。
            rows = connection.execute(
                """
                SELECT sec.section_id, c.course_code, c.title, c.credit AS credits,
                       sec.section_no AS section_number, sec.term,
                       -- 老師網頁用：完整課碼、英文課名、人數上限、目前修課人數
                       sec.section_code, c.title_en, sec.capacity,
                       (SELECT count(*) FROM public.enrollments AS e
                        WHERE e.section_id = sec.section_id AND e.status = 'enrolled') AS enrolled_count,
                       m.day_of_week, p.start_time, p.end_time
                FROM public.instructors AS i
                LEFT JOIN (
                    public.section_instructors AS si
                    JOIN public.sections AS sec
                        ON sec.section_id = si.section_id AND sec.term = %s
                ) ON si.instructor_id = i.instructor_id
                LEFT JOIN public.courses AS c ON c.course_id = sec.course_id
                LEFT JOIN public.schedules AS m ON m.section_id = sec.section_id
                LEFT JOIN public.periods AS p ON p.period_code = m.period_code
                WHERE i.user_id = %s
                ORDER BY sec.section_id, m.day_of_week, p.sort_order
                """,
                (term, principal.user_id),
            ).fetchall()
    except (Error, KeyError, ValueError):
        return Result(False, "internal_error", "Unable to load instructor sections.", None)

    if not rows:
        return Result(False, "forbidden", "An instructor profile is required.", None)

    sections: dict[int, CourseSection] = {}
    for row in rows:
        section_id = row["section_id"]
        if section_id is None:
            continue
        if section_id not in sections:
            sections[section_id] = CourseSection(
                section_id=section_id,
                course_code=row["course_code"],
                title=row["title"],
                credits=row["credits"],
                section_number=row["section_number"],
                term=row["term"],
                schedules=[],
                section_code=row["section_code"],
                title_en=row["title_en"],
                capacity=row["capacity"],
                enrolled_count=row["enrolled_count"],
            )
        if row["day_of_week"] is not None:
            sections[section_id].schedules.append(
                MeetingSchedule(row["day_of_week"], row["start_time"], row["end_time"])
            )
    return Result(True, "ok", "Instructor sections loaded.", list(sections.values()))


def find_section_id(principal: Principal, section_code: str) -> Result[int]:
    """完整課碼（例：CS1012701）→ section_id。給教師 agent 用，權限由 list_students 再檢查。"""
    if (
        not isinstance(principal, Principal)
        or type(principal.user_id) is not int
        or not 1 <= principal.user_id <= 2_147_483_647
    ):
        return Result(False, "unauthenticated", "Authentication is required.", None)
    if principal.role != "instructor":
        return Result(False, "forbidden", "Instructor access is required.", None)
    # 模型可能寫成「cs1012 701」或「CS1012-701」：去掉空白和連字號、轉大寫
    code = re.sub(r"[\s-]", "", section_code).upper() if isinstance(section_code, str) else ""
    if not re.fullmatch(r"[A-Z0-9]{1,20}", code):
        return Result(False, "invalid_input", "Enter the full course code, for example CS1012701.", None)

    try:
        with get_connection() as connection:
            row = connection.execute(
                "SELECT section_id FROM public.sections WHERE section_code = %s", (code,)
            ).fetchone()
    except Error:
        return Result(False, "internal_error", "Unable to look up the course code.", None)
    if row is None:
        return Result(False, "not_found", f"No section has the course code {code}.", None)
    return Result(True, "ok", "Section found.", row["section_id"])


def list_students(
    principal: Principal, section_id: int, status: RosterStatusFilter = "enrolled"
) -> Result[list[RosterStudent]]:
    if (
        not isinstance(principal, Principal)
        or type(principal.user_id) is not int
        or not 1 <= principal.user_id <= 2_147_483_647
    ):
        return Result(False, "unauthenticated", "Authentication is required.", None)
    if principal.role != "instructor":
        return Result(False, "forbidden", "Instructor access is required.", None)
    if type(section_id) is not int or not 1 <= section_id <= 2_147_483_647:
        return Result(False, "invalid_input", "Invalid section ID.", None)
    if status not in ("enrolled", "dropped", "all"):
        return Result(False, "invalid_input", "Invalid enrollment status filter.", None)

    try:
        with get_connection() as connection:
            # authorized：登入的老師是否在 section_instructors 裡是這班的老師。
            # 沒有權限時不 join 修課紀錄，只回傳一列 authorized = false。
            rows = connection.execute(
                """
                SELECT a.authorized,
                       s.student_id, s.student_number, s.name, s.email, e.grade, e.status, e.dropped_at
                FROM public.sections AS sec
                CROSS JOIN LATERAL (
                    SELECT EXISTS (
                        SELECT 1
                        FROM public.section_instructors AS si
                        JOIN public.instructors AS i ON i.instructor_id = si.instructor_id
                        WHERE si.section_id = sec.section_id AND i.user_id = %(user_id)s
                    ) AS authorized
                ) AS a
                LEFT JOIN public.enrollments AS e
                    ON e.section_id = sec.section_id AND a.authorized
                    AND (%(status)s = 'all' OR e.status = %(status)s)
                LEFT JOIN public.students AS s ON s.student_id = e.student_id
                WHERE sec.section_id = %(section_id)s
                ORDER BY s.student_number
                """,
                {"user_id": principal.user_id, "section_id": section_id, "status": status},
            ).fetchall()
    except (Error, KeyError, ValueError):
        return Result(False, "internal_error", "Unable to load the section roster.", None)

    if not rows:
        return Result(False, "not_found", "Section not found.", None)
    if not rows[0]["authorized"]:
        return Result(False, "forbidden", "Only the assigned instructor can view the roster.", None)

    students = [
        RosterStudent(
            student_id=row["student_id"],
            name=row["name"],
            email=row["email"],
            grade=row["grade"],
            status=row["status"],
            dropped_at=row["dropped_at"],
            student_number=row["student_number"],
        )
        for row in rows
        if row["student_id"] is not None
    ]
    return Result(True, "ok", "Section roster loaded.", students)


def set_grade(
    principal: Principal, section_id: int, student_id: int, grade: Decimal
) -> Result[None]:
    if (
        not isinstance(principal, Principal)
        or type(principal.user_id) is not int
        or not 1 <= principal.user_id <= 2_147_483_647
    ):
        return Result(False, "unauthenticated", "Authentication is required.", None)
    if principal.role != "instructor":
        return Result(False, "forbidden", "Instructor access is required.", None)
    if any(
        type(identifier) is not int or not 1 <= identifier <= 2_147_483_647
        for identifier in (section_id, student_id)
    ):
        return Result(False, "invalid_input", "Invalid section or student ID.", None)
    if (
        not isinstance(grade, Decimal)
        or not grade.is_finite()
        or not 0 <= grade <= 100
        or grade.as_tuple().exponent < -2
    ):
        return Result(False, "invalid_input", "Grade must be between 0 and 100 with at most two decimal places.", None)

    for _ in range(3):
        try:
            with get_connection() as connection:
                student = connection.execute(
                    "SELECT student_id FROM public.students WHERE student_id = %s FOR UPDATE",
                    (student_id,),
                ).fetchone()
                section = connection.execute(
                    "SELECT section_id FROM public.sections WHERE section_id = %s FOR SHARE",
                    (section_id,),
                ).fetchone()
                if section is None:
                    return Result(False, "not_found", "Section not found.", None)
                # 一班可有多位老師：登入的老師要是其中一位（鎖住指派紀錄，評分期間不被移除）
                assigned = connection.execute(
                    """
                    SELECT 1
                    FROM public.section_instructors AS si
                    JOIN public.instructors AS i ON i.instructor_id = si.instructor_id
                    WHERE si.section_id = %s AND i.user_id = %s
                    FOR SHARE OF si, i
                    """,
                    (section_id, principal.user_id),
                ).fetchone()
                if assigned is None:
                    return Result(False, "forbidden", "Only the assigned instructor can set grades.", None)

                if student is None:
                    return Result(False, "not_found", "Student not found.", None)

                updated = connection.execute(
                    """
                    UPDATE public.enrollments
                    SET grade = %s
                    WHERE section_id = %s AND student_id = %s AND status = 'enrolled'
                    RETURNING student_id
                    """,
                    (grade, section_id, student_id),
                ).fetchone()
                if updated is None:
                    return Result(False, "not_enrolled", "An active enrollment is required.", None)
            return Result(True, "ok", "Grade saved.", None)
        except (DeadlockDetected, SerializationFailure):
            continue
        except (Error, KeyError, ValueError):
            return Result(False, "internal_error", "Unable to save the grade.", None)

    return Result(False, "retryable_conflict", "Unable to save the grade after three attempts.", None)


# ----------------
# 教師授權碼管理
#   老師只能看、只能發自己授課的班 ( section_instructors )
#   學生拿授權碼到「授權碼選課」加選：可以略過選課範圍、可選班級、人數上限，但衝堂和 18 學分還是要檢查
#   ( 學生使用授權碼的規則在 student_service._use_auth_code )
# ----------------
AUTH_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"     # 去掉容易看錯的 0 O 1 I
AUTH_CODE_LENGTH = 8
MAX_ISSUE = 10              # 一次最多產生幾組
MAX_UNUSED = 50             # 每班最多同時有幾組未使用的


def _instructor_error(principal):
    if (
        not isinstance(principal, Principal)
        or type(principal.user_id) is not int
        or not 1 <= principal.user_id <= 2_147_483_647
    ):
        return Result(False, "unauthenticated", "Authentication is required.", None)
    if principal.role != "instructor":
        return Result(False, "forbidden", "Instructor access is required.", None)
    return None


def _valid_section_id(section_id):
    return type(section_id) is int and 1 <= section_id <= 2_147_483_647


# 登入的老師在這班的 instructor_id；不是這班的老師 → None
def _assigned_instructor(connection, section_id, user_id):
    row = connection.execute(
        """
        SELECT i.instructor_id
        FROM public.section_instructors AS si
        JOIN public.instructors AS i ON i.instructor_id = si.instructor_id
        WHERE si.section_id = %s AND i.user_id = %s
        """,
        (section_id, user_id),
    ).fetchone()
    return row["instructor_id"] if row else None


# 這班的授權碼和使用情形 ( 新發的在前 )
# data: [{code, issued_at, issued_by, used_at, student_number, student_name}, ...]
def list_auth_codes(principal: Principal, section_id: int) -> Result[list[dict]]:
    error = _instructor_error(principal)
    if error:
        return error
    if not _valid_section_id(section_id):
        return Result(False, "invalid_input", "Invalid section ID.", None)

    try:
        with get_connection() as connection:
            if connection.execute(
                "SELECT 1 FROM public.sections WHERE section_id = %s", (section_id,)
            ).fetchone() is None:
                return Result(False, "not_found", "Section not found.", None)
            if _assigned_instructor(connection, section_id, principal.user_id) is None:
                return Result(False, "forbidden", "Only the assigned instructor can view authorization codes.", None)
            rows = connection.execute(
                """
                SELECT a.code, a.issued_at, i.name AS issued_by, a.used_at,
                       s.student_number, s.name AS student_name
                FROM public.authorization_codes AS a
                JOIN public.instructors AS i ON i.instructor_id = a.issued_by
                LEFT JOIN public.students AS s ON s.student_id = a.used_by
                WHERE a.section_id = %s
                ORDER BY a.issued_at DESC, a.code
                """,
                (section_id,),
            ).fetchall()
    except (Error, KeyError, ValueError):
        return Result(False, "internal_error", "Unable to load authorization codes.", None)
    return Result(True, "ok", "Authorization codes loaded.", [dict(row) for row in rows])


# 產生 count 組授權碼 ( 1 ~ MAX_ISSUE )，發放者記為登入的老師
# data: 新的授權碼 [code, ...]
def issue_auth_codes(principal: Principal, section_id: int, count: int) -> Result[list[str]]:
    error = _instructor_error(principal)
    if error:
        return error
    if not _valid_section_id(section_id):
        return Result(False, "invalid_input", "Invalid section ID.", None)
    if type(count) is not int or not 1 <= count <= MAX_ISSUE:
        return Result(False, "invalid_input", f"You can issue 1 to {MAX_ISSUE} codes at a time.", None)

    for _ in range(3):
        try:
            with get_connection() as connection:
                # 鎖住這班，同時發放時「未使用的數量」不會算錯
                if connection.execute(
                    "SELECT 1 FROM public.sections WHERE section_id = %s FOR UPDATE", (section_id,)
                ).fetchone() is None:
                    return Result(False, "not_found", "Section not found.", None)
                instructor_id = _assigned_instructor(connection, section_id, principal.user_id)
                if instructor_id is None:
                    return Result(False, "forbidden", "Only the assigned instructor can issue authorization codes.", None)

                unused = connection.execute(
                    "SELECT count(*) AS n FROM public.authorization_codes WHERE section_id = %s AND used_by IS NULL",
                    (section_id,),
                ).fetchone()["n"]
                if unused + count > MAX_UNUSED:
                    return Result(False, "invalid_input",
                                  f"This section already has {unused} unused codes (limit {MAX_UNUSED}).", None)

                # 隨機產生；萬一和現有的重複 ( 主鍵衝突 ) 就跳過再產生
                codes = []
                while len(codes) < count:
                    code = "".join(secrets.choice(AUTH_CODE_ALPHABET) for _ in range(AUTH_CODE_LENGTH))
                    inserted = connection.execute(
                        """
                        INSERT INTO public.authorization_codes (code, section_id, issued_by)
                        VALUES (%s, %s, %s)
                        ON CONFLICT (code) DO NOTHING
                        RETURNING code
                        """,
                        (code, section_id, instructor_id),
                    ).fetchone()
                    if inserted:
                        codes.append(inserted["code"])
            return Result(True, "ok", f"Issued {len(codes)} authorization codes.", codes)
        except (DeadlockDetected, SerializationFailure):
            continue
        except (Error, KeyError, ValueError):
            return Result(False, "internal_error", "Unable to issue authorization codes.", None)

    return Result(False, "retryable_conflict", "Unable to issue authorization codes after three attempts.", None)
