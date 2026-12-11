import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from agent.student_interface import StudentAgentInterface
from backend import app as web
from backend.service_contracts import Principal, Registration, Result


class StudentInstructorIntegrationTests(unittest.TestCase):
    student = Principal(7, "student")
    teacher = Principal(9, "instructor")

    def setUp(self):
        self.enterContext(patch("psycopg.connect", side_effect=AssertionError("Unexpected database access")))
        self.client = self.enterContext(TestClient(web.app, follow_redirects=False))
        self.addCleanup(self.client.get, "/logout")

    def login(self, principal):
        with patch.object(web.auth_service, "authenticate", return_value=Result(True, "ok", "", principal)):
            response = self.client.post("/login", data={"Username": "test-account", "Password": "fixture"})
        self.assertEqual(response.status_code, 303)
        return response.headers["location"]

    def test_role_homepages_and_legacy_teacher_link(self):
        self.assertEqual(self.client.get("/").headers["location"], "/login.html")
        self.assertEqual(self.client.get("/teacher.html").headers["location"], "/login.html")
        self.assertEqual(self.login(self.student), "/index.html")
        for page in web.STUDENT_PAGES:
            self.assertEqual(self.client.get("/" + page).content, (web.FRONTEND / page).read_bytes())
        self.assertEqual(self.client.get("/teacher.html").headers["location"], "/index.html")
        self.assertEqual(self.client.get("/instructor.html").status_code, 403)
        self.assertEqual(self.login(self.teacher), "/instructor.html")
        self.assertEqual(self.client.get("/teacher.html").headers["location"], "/instructor.html")
        self.assertEqual(self.client.get("/index.html").headers["location"], "/instructor.html")

    def test_both_instructor_query_routes_use_same_agent(self):
        self.login(self.teacher)
        answer = {"ok": True, "code": "ok", "message": "Fixture answer", "data": {"answer": "Fixture answer"}}
        with patch.object(web.instructor_agent, "query", return_value=answer) as query:
            for path in ("/chat", "/instructor-agent/query"):
                response = self.client.post(path, json={"message": "List my sections."})
                self.assertEqual(response.json(), answer)
        self.assertEqual(query.call_count, 2)
        for call in query.call_args_list:
            self.assertEqual(call.args, (self.teacher, "List my sections."))

    def test_student_agent_preview_and_confirmation_keep_outbox_dispatch(self):
        self.login(self.student)
        with patch("agent.student_interface.build_student_graph") as build:
            student_agent = StudentAgentInterface()

        def preview(_messages, *, context):
            self.assertEqual(context.principal, self.student)
            context.pending.update(action="add", section_id=4, code="CSWEB1001", title="Fixture Course", auth_code=None)
            return {"messages": [AIMessage(content="Fixture preview")]}

        build.return_value.invoke.side_effect = preview
        added = Result(True, "ok", "Course added.", Registration(4, 3, "enrolled"))
        with (
            patch.object(web, "_student_agent", return_value=student_agent),
            patch.object(web.student_service, "add_course", return_value=added) as add,
            patch.object(web.outbox, "send_pending") as send,
        ):
            response = self.client.post("/chat", json={"message": "Add CSWEB1001"})
            confirmation = response.json()["data"]["confirm"]["id"]
            add.assert_not_called()
            send.assert_not_called()
            response = self.client.post("/chat/confirm", json={"id": confirmation, "approved": True})
            self.assertTrue(response.json()["ok"])
            add.assert_called_once_with(self.student, 4, None)
            send.assert_called_once_with()
            replay = self.client.post("/chat/confirm", json={"id": confirmation, "approved": True})
            self.assertEqual(replay.status_code, 404)
            send.assert_called_once_with()
