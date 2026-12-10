import unittest
from decimal import Decimal
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from starlette.middleware.sessions import SessionMiddleware

import backend.app as web
from agent.instructor_grade_adapter import GradeRequest
from agent.instructor_tools import InstructorToolContext
from backend.instructor_agent_routes import create_instructor_agent_router
from backend.service_contracts import CourseSection, Principal, Result, RosterStudent


class InstructorAgentRouteTests(unittest.TestCase):
    query_url = "/instructor-agent/query"
    prepare_url = "/instructor-agent/grade-updates/prepare"
    query_message = "Show my courses for 1151."
    grade_message = "Change Mira Vesper's grade to 95 in CS2002 section 301 for 1151."
    owner = Principal(7, "instructor")
    other = Principal(8, "instructor")
    student = Principal(9, "student")

    def setUp(self):
        self.enterContext(patch("psycopg.connect", side_effect=AssertionError("Database access is forbidden")))
        graph = self.enterContext(patch("agent.instructor_interface.build_instructor_graph"))
        self.query = graph.return_value.invoke
        self.query.return_value = {"messages": [AIMessage(content="You teach Data Structures.")]}

        model = self.enterContext(patch("agent.instructor_grade_adapter.ChatOllama"))
        self.extract = model.return_value.with_structured_output.return_value.invoke
        self.extract.return_value = GradeRequest(
            course_code="CS2002", section_number="301", term="1151", student_name="Mira Vesper", grade="95",
        )
        sections = Result(True, "ok", "Sections loaded.", [
            CourseSection(4, "CS2002", "Data Structures", 3, "301", "1151", []),
        ])
        roster = Result(True, "ok", "Roster loaded.", [
            RosterStudent(21, "Mira Vesper", "mira@example.com", Decimal("92.00"), "enrolled", None),
        ])
        self.enterContext(patch("agent.instructor_grade_adapter.list_my_sections", return_value=sections))
        self.enterContext(patch("agent.instructor_grade_adapter.list_students", return_value=roster))
        self.enterContext(patch("agent.instructor_grade_workflow.list_students", return_value=roster))
        self.write = self.enterContext(patch("agent.instructor_grade_workflow.set_grade"))
        self.write.return_value = Result(True, "ok", "Grade saved.", None)
        self.authenticate = self.enterContext(patch.object(web.auth_service, "authenticate"))

        app = FastAPI()
        app.add_middleware(SessionMiddleware, secret_key="mock-session-signing-key")
        app.add_exception_handler(web.NotLoggedIn, web.not_logged_in)
        app.add_api_route("/login", web.login, methods=["POST"])
        app.include_router(create_instructor_agent_router(web.require_user, web.respond))
        self.client = self.enterContext(TestClient(app, follow_redirects=False))
        graph.assert_called_once_with()

    def login(self, principal):
        self.authenticate.return_value = Result(True, "ok", "Logged in.", principal)
        response = self.client.post("/login", data={"Username": "mock-user", "Password": "mock-password"})
        self.assertEqual(response.status_code, 303)

    def assert_result(self, response, status, code):
        self.assertEqual(response.status_code, status)
        payload = response.json()
        self.assertEqual(set(payload), {"ok", "code", "message", "data"})
        self.assertIs(payload["ok"], code == "ok")
        self.assertEqual(payload["code"], code)
        if code != "ok":
            self.assertIsNone(payload["data"])
        return payload

    def prepare(self):
        response = self.client.post(self.prepare_url, json={"message": self.grade_message})
        result = self.assert_result(response, 200, "ok")["data"]
        self.assertEqual(result["preview"]["current_grade"], "92.00")
        self.assertEqual(result["preview"]["proposed_grade"], "95")
        self.assertRegex(result["thread_id"], r"^[0-9a-f]{32}$")
        self.write.assert_not_called()
        return result["thread_id"]

    def confirm(self, thread_id, **body):
        return self.client.post(f"/instructor-agent/grade-updates/{thread_id}/confirm", json=body)

    def test_query_uses_signed_session_principal(self):
        self.login(self.owner)
        response = self.client.post(self.query_url, json={"message": self.query_message})
        result = self.assert_result(response, 200, "ok")
        self.assertEqual(result["data"], {"answer": "You teach Data Structures."})
        args, kwargs = self.query.call_args
        self.assertEqual(args[0]["messages"][0].content, self.query_message)
        self.assertEqual(kwargs["context"], InstructorToolContext(self.owner))
        self.write.assert_not_called()

    def test_all_routes_require_an_instructor_session(self):
        for principal, status, code in ((None, 401, "unauthenticated"), (self.student, 403, "forbidden")):
            with self.subTest(code=code):
                if principal is not None:
                    self.login(principal)
                self.assert_result(self.client.post(self.query_url, json={"message": self.query_message}), status, code)
                self.assert_result(self.client.post(self.prepare_url, json={"message": self.grade_message}), status, code)
                self.assert_result(self.confirm("0" * 32, approved=True), status, code)
        self.query.assert_not_called()
        self.extract.assert_not_called()
        self.write.assert_not_called()

    def test_body_identity_fields_are_rejected(self):
        self.login(self.student)
        response = self.client.post(self.prepare_url, json={
            "message": self.grade_message, "user_id": self.owner.user_id, "role": "instructor",
        })
        self.assert_result(response, 400, "invalid_input")
        self.extract.assert_not_called()
        self.write.assert_not_called()

    def test_instructor_can_prepare_without_writing(self):
        self.login(self.owner)
        self.prepare()

    def test_invalid_thread_ids_and_non_boolean_decisions_cannot_write(self):
        self.login(self.owner)
        thread_id = self.prepare()
        self.assert_result(self.confirm("bad-id", approved=True), 400, "invalid_input")
        self.assert_result(self.confirm("0" * 32, approved=True), 404, "not_found")
        for body in ({}, {"approved": "true"}, {"approved": 1}, {"approved": None}):
            with self.subTest(body=body):
                self.assert_result(self.confirm(thread_id, **body), 400, "invalid_input")
        self.write.assert_not_called()
        self.assert_result(self.confirm(thread_id, approved=False), 200, "ok")

    def test_other_instructor_cannot_confirm(self):
        self.login(self.owner)
        thread_id = self.prepare()
        self.login(self.other)
        self.assert_result(self.confirm(thread_id, approved=True), 403, "forbidden")
        self.write.assert_not_called()
        self.login(self.owner)
        self.assert_result(self.confirm(thread_id, approved=False), 200, "ok")

    def test_rejection_consumes_pending_request_without_writing(self):
        self.login(self.owner)
        thread_id = self.prepare()
        result = self.assert_result(self.confirm(thread_id, approved=False), 200, "ok")
        self.assertEqual(result["message"], "Grade update rejected.")
        self.assert_result(self.confirm(thread_id, approved=True), 404, "not_found")
        self.write.assert_not_called()

    def test_approval_writes_once_using_shared_workflow(self):
        self.login(self.owner)
        thread_id = self.prepare()
        result = self.assert_result(self.confirm(thread_id, approved=True), 200, "ok")
        self.assertEqual(result["message"], "Grade saved.")
        self.assert_result(self.confirm(thread_id, approved=True), 404, "not_found")
        self.write.assert_called_once_with(self.owner, 4, 21, Decimal("95"))
