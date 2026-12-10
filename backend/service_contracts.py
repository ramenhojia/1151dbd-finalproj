from dataclasses import dataclass
from datetime import datetime, time
from decimal import Decimal
from typing import Generic, Literal, Protocol, TypeVar


Role = Literal["student", "instructor"]
EnrollmentStatus = Literal["enrolled", "dropped"]
RosterStatusFilter = Literal["enrolled", "dropped", "all"]
ResultCode = Literal[
    # instructor end
    "ok",
    "unauthenticated",
    "forbidden",
    "invalid_input",
    "not_found",
    "already_enrolled",
    "not_enrolled",
    "duplicate_course",
    "credit_limit",
    "schedule_conflict",
    "retryable_conflict",
    "internal_error",

    # student end
    "wrong_phase",
    "not_eligible",
    "section_full",
    "section_closed",
    "code_required",
    "dept_only",
    "invalid_code",
    "code_used",
    "already_in_list",      # 已經在待選清單 / 初選志願裡
    "email_failed",         # 寄信失敗 ( Gmail 沒授權、API 錯誤 )
]
T = TypeVar("T")


@dataclass(frozen=True, slots=True)
class Principal:
    user_id: int
    role: Role


@dataclass(frozen=True, slots=True)
class Result(Generic[T]):
    ok: bool
    code: ResultCode
    message: str
    data: T | None


@dataclass(frozen=True, slots=True)
class CourseEnrollment:
    section_id: int
    course_id: int
    course_code: str
    title: str
    credits: int
    term: str
    section_number: str
    grade: Decimal | None
    # 學生端新增 ( 放最後並給預設值，不影響原本按位置建立的地方 )
    section_code: str = ""          # 完整課碼 ex: CS2002301 ( course_code 只有前六碼 CS2002 )
    title_en: str = ""              # 英文課名，agent 用


@dataclass(frozen=True, slots=True)
class RosterStudent:
    student_id: int
    name: str
    email: str
    grade: Decimal | None
    status: EnrollmentStatus
    dropped_at: datetime | None
    # 老師網頁新增 ( 放最後並給預設值，B 的測試按位置傳前 6 個參數不受影響 )
    student_number: str = ""        # 學號 ex: B11415102


@dataclass(frozen=True, slots=True)
class MeetingSchedule:
    day_of_week: int
    start_time: time
    end_time: time


@dataclass(frozen=True, slots=True)
class CourseSection:
    section_id: int
    course_code: str
    title: str
    credits: int
    section_number: str
    term: str
    schedules: list[MeetingSchedule]
    # 學生端新增 ( 放最後並給預設值，B 的測試按位置傳前 7 個參數不受影響 )
    section_code: str = ""          # 完整課碼 ex: CS2002301 ( course_code 只有前六碼 CS2002 )
    title_en: str = ""              # 英文課名，agent 比對用
    capacity: int | None = None     # 人數上限 ( None: 不限 )
    enrolled_count: int = 0         # 目前已選人數


@dataclass(frozen=True, slots=True)
class Registration:
    section_id: int
    total_credits: int
    status: Literal["enrolled"]


class CourseService(Protocol):
    def search_courses(
        self, principal: Principal, keyword: str, term: str
    ) -> Result[list[CourseSection]]: ...

    def add_course(self, principal: Principal, section_id: int) -> Result[Registration]: ...

    def drop_course(self, principal: Principal, section_id: int) -> Result[None]: ...

    def list_my_courses(
        self, principal: Principal, term: str
    ) -> Result[list[CourseEnrollment]]: ...

    def list_my_sections(self, principal: Principal, term: str) -> Result[list[CourseSection]]: ...

    def list_students(
        self, principal: Principal, section_id: int, status: RosterStatusFilter = "enrolled"
    ) -> Result[list[RosterStudent]]: ...

    def set_grade(
        self, principal: Principal, section_id: int, student_id: int, grade: Decimal
    ) -> Result[None]: ...
