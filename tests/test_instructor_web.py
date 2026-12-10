import unittest
from decimal import Decimal
from io import BytesIO
from unittest.mock import patch

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from backend import app as web
from backend.service_contracts import CourseSection, Principal, Result, RosterStudent


class InstructorWebTests(unittest.TestCase):
    teacher = Principal(7, "instructor")
    other_teacher = Principal(8, "instructor")
    student = Principal(20, "student")
    section = CourseSection(4, "CS101", "Introduction", 3, "01", "1151", [])
    thread = "a" * 32
    prepare_url = "/instructor-agent/grade-updates/prepare"
    export_url = "/sections/4/grades.xlsx"

    def setUp(self):
        self.enterContext(patch("psycopg.connect", side_effect=AssertionError("Database is forbidden")))
        self.authenticate = self.enterContext(patch.object(web.auth_service, "authenticate"))
        self.client = self.enterContext(TestClient(web.app, follow_redirects=False))
        self.addCleanup(self.client.get, "/logout")

    def login(self, principal):
        self.authenticate.return_value = Result(True, "ok", "Logged in.", principal)
        return self.client.post("/login", data={"Username": "mock-user", "Password": "mock-password"})

    def mock_agent(self):
        self.prepare = self.enterContext(patch(
            "agent.instructor_interface.InstructorAgentInterface.prepare_grade_update",
            return_value={"ok": True, "code": "ok", "message": "Pending", "data": {"thread_id": self.thread}},
        ))
        self.resume = self.enterContext(patch(
            "agent.instructor_interface.InstructorAgentInterface.resume_grade_update",
            return_value={"ok": True, "code": "ok", "message": "Resolved", "data": None},
        ))

    def confirm(self, approved=True):
        return self.client.post(
            f"/instructor-agent/grade-updates/{self.thread}/confirm", json={"approved": approved},
        )

    def test_page_requires_instructor_and_preserves_student_login(self):
        anonymous = self.client.get("/instructor.html")
        self.assertEqual((anonymous.status_code, anonymous.headers["location"]), (303, "/login.html"))
        self.assertEqual(self.login(self.student).headers["location"], "/index.html")
        self.assertEqual(self.client.get("/instructor.html").status_code, 403)
        self.assertEqual(self.client.get("/index.html").status_code, 200)
        self.assertEqual(self.login(self.teacher).headers["location"], "/instructor.html")
        self.assertEqual(self.client.get("/").headers["location"], "/instructor.html")
        response = self.client.get("/instructor.html")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertIn("教師授課管理", response.text)

    def test_export_denies_anonymous_student_and_other_sections(self):
        self.assertEqual(self.client.get(self.export_url).status_code, 401)
        self.login(self.student)
        self.assertEqual(self.client.get(self.export_url).status_code, 403)
        self.login(self.teacher)
        with patch.object(web.instructor_service, "list_my_sections", return_value=Result(True, "ok", "", [])):
            with patch.object(web.instructor_service, "list_students") as roster:
                self.assertEqual(self.client.get(self.export_url).status_code, 403)
                roster.assert_not_called()

    def test_roster_ownership_is_checked_again_before_export(self):
        self.login(self.teacher)
        with patch.object(web.instructor_service, "list_my_sections",
                          return_value=Result(True, "ok", "", [self.section])):
            with patch.object(web.instructor_service, "list_students",
                              return_value=Result(False, "forbidden", "Access denied.", None)) as roster:
                response = self.client.get(self.export_url)
        self.assertEqual(response.status_code, 403)
        roster.assert_called_once_with(self.teacher, 4, "enrolled")

    def test_excel_exports_every_active_row_with_safe_cell_types(self):
        self.login(self.teacher)
        students = [
            RosterStudent(21, '=HYPERLINK("example")', "", Decimal("92.50"), "enrolled", None),
            RosterStudent(22, "+example", "", None, "enrolled", None),
            RosterStudent(23, "Dropped", "", None, "dropped", None),
        ] + [
            RosterStudent(i, f"Student {i}", "", None, "enrolled", None) for i in range(24, 45)
        ]
        with patch.object(web.instructor_service, "list_my_sections",
                          return_value=Result(True, "ok", "", [self.section])):
            with patch.object(web.instructor_service, "list_students",
                              return_value=Result(True, "ok", "", students)) as roster:
                response = self.client.get(self.export_url + "?page=1&q=nomatch")
        roster.assert_called_once_with(self.teacher, 4, "enrolled")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-disposition"], 'attachment; filename="CS101_01_1151_Grades.xlsx"')
        workbook = load_workbook(BytesIO(response.content))
        self.addCleanup(workbook.close)
        sheet = workbook.active
        self.assertEqual(sheet.max_row, 24)
        self.assertEqual((sheet["A2"].value, sheet["A2"].data_type), ("21", "s"))
        self.assertEqual((sheet["B2"].value, sheet["B2"].data_type), (students[0].name, "s"))
        self.assertEqual(sheet["B3"].data_type, "s")
        self.assertEqual(sheet["D2"].value, 92.5)
        self.assertIsNone(sheet["D3"].value)
        self.assertNotIn("23", [value for (value,) in sheet.iter_rows(min_row=2, max_col=1, values_only=True)])

    def test_logout_revokes_copied_cookie_and_pending_thread_after_relogin(self):
        self.mock_agent()
        self.login(self.teacher)
        signed_cookie = self.client.cookies["session"]
        response = self.client.post(self.prepare_url, json={"message": "Prepare grade update."})
        self.assertEqual(response.json()["data"]["thread_id"], self.thread)
        self.client.get("/logout")
        self.client.cookies.set("session", signed_cookie)
        self.assertEqual(self.confirm().status_code, 401)
        self.client.cookies.clear()
        self.login(self.teacher)
        self.assertEqual(self.confirm().status_code, 404)
        self.resume.assert_not_called()

    def test_opening_login_page_also_revokes_pending_thread(self):
        self.mock_agent()
        self.login(self.teacher)
        self.assertEqual(self.client.post(self.prepare_url, json={"message": "Prepare."}).status_code, 200)
        self.client.get("/login.html")
        self.login(self.teacher)
        self.assertEqual(self.confirm().status_code, 404)
        self.resume.assert_not_called()

    def test_pending_confirmation_is_session_bound_and_single_use(self):
        self.mock_agent()
        self.login(self.teacher)
        self.assertEqual(self.client.post(self.prepare_url, json={"message": "Prepare."}).status_code, 200)
        with TestClient(web.app, follow_redirects=False) as other:
            self.authenticate.return_value = Result(True, "ok", "Logged in.", self.other_teacher)
            other.post("/login", data={"Username": "mock-user", "Password": "mock-password"})
            response = other.post(f"/instructor-agent/grade-updates/{self.thread}/confirm", json={"approved": True})
            self.assertEqual(response.status_code, 404)
            other.get("/logout")
        self.resume.assert_not_called()
        self.assertEqual(self.confirm(approved=False).status_code, 200)
        self.assertEqual(self.confirm().status_code, 404)
        self.resume.assert_called_once_with(self.teacher, self.thread, False)
