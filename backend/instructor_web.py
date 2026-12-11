"""教師登入狀態與成績匯出。"""

import re
import secrets
from dataclasses import dataclass, field
from io import BytesIO
from threading import Lock
from time import monotonic

from fastapi import Request
from fastapi.responses import Response
from openpyxl import Workbook

from backend.service_contracts import CourseSection, RosterStudent


@dataclass
class InstructorSession:
    expires_at: float
    lock: Lock = field(default_factory=Lock)
    pending: set[str] = field(default_factory=set)

    def is_active(self) -> bool:
        return monotonic() < self.expires_at


class InstructorSessions:
    def __init__(self, max_age: int):
        self._max_age = max_age
        self._sessions: dict[str, InstructorSession] = {}
        self._lock = Lock()

    def start(self, request: Request) -> None:
        token = secrets.token_urlsafe(32)
        with self._lock:
            self._sessions = {key: state for key, state in self._sessions.items() if state.is_active()}
            self._sessions[token] = InstructorSession(monotonic() + self._max_age)
        request.session["instructor_session"] = token

    def get(self, request: Request) -> InstructorSession | None:
        with self._lock:
            state = self._sessions.get(request.session.get("instructor_session"))
            return state if state and state.is_active() else None

    def end(self, request: Request) -> None:
        with self._lock:
            state = self._sessions.pop(request.session.get("instructor_session"), None)
        if state:
            with state.lock:
                state.expires_at = 0
                state.pending.clear()
        request.session.clear()


def grades_workbook(section: CourseSection, students: list[RosterStudent]) -> Response:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "成績"
    sheet.append(("學生 ID", "姓名", "修課狀態", "成績"))
    enrolled = (student for student in students if student.status == "enrolled")
    for row, student in enumerate(enrolled, start=2):
        # 強制使用文字儲存學生 ID 和姓名，避免 Excel 將它們解讀為公式。
        sheet.cell(row, 1, str(student.student_id)).data_type = "s"
        sheet.cell(row, 2, student.name).data_type = "s"
        sheet.cell(row, 3, "已選修")
        sheet.cell(row, 4, student.grade)

    output = BytesIO()
    workbook.save(output)
    components = (section.course_code, section.section_number, section.term)
    filename = "_".join(re.sub(r"[^A-Za-z0-9-]", "_", value) for value in components)
    return Response(
        output.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}_Grades.xlsx"', "Cache-Control": "no-store"},
    )
