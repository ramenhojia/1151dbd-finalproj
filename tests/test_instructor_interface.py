import json
import unittest
from decimal import Decimal
from unittest.mock import patch

from langchain_core.messages import AIMessage, ToolMessage

from agent.instructor_grade_adapter import GradeRequest
from agent.instructor_interface import InstructorAgentInterface
from agent.instructor_tools import InstructorToolContext
from backend.service_contracts import CourseSection, Principal, Result, RosterStudent


class InstructorAgentInterfaceTests(unittest.TestCase):
    def setUp(self):
        self.owner = Principal(7, "instructor")
        self.other = Principal(8, "instructor")
        self.student = Principal(9, "student")
        self.request = "Change Mira Vesper's grade to 95 in CS2002 section 301 for 1151."
        graph_builder = self.enterContext(patch("agent.instructor_interface.build_instructor_graph"))
        self.graph = graph_builder.return_value
        extractor_model = self.enterContext(patch("agent.instructor_grade_adapter.ChatOllama"))
        self.extract = extractor_model.return_value.with_structured_output.return_value.invoke
        self.extract.return_value = GradeRequest(
            course_code="CS2002", section_number="301", term="1151",
            student_name="Mira Vesper", grade="95",
        )
        self.sections = self.enterContext(patch("agent.instructor_grade_adapter.list_my_sections"))
        self.sections.return_value = Result(True, "ok", "Sections loaded.", [
            CourseSection(4, "CS2002", "Data Structures", 3, "301", "1151", [])
        ])
        roster = Result(True, "ok", "Roster loaded.", [
            RosterStudent(21, "Mira Vesper", "mira@example.com", Decimal("92.00"), "enrolled", None)
        ])
        self.enterContext(patch("agent.instructor_grade_adapter.list_students", return_value=roster))
        self.enterContext(patch("agent.instructor_grade_workflow.list_students", return_value=roster))
        self.write = self.enterContext(patch("agent.instructor_grade_workflow.set_grade"))
        self.write.return_value = Result(True, "ok", "Grade saved.", None)
        self.interface = InstructorAgentInterface()
        graph_builder.assert_called_once_with()
        extractor_model.assert_called_once_with(model="llama3.2:3b", temperature=0)

    def assert_result(self, result, code):
        self.assertEqual(set(result), {"ok", "code", "message", "data"})
        self.assertIsInstance(result["message"], str)
        self.assertEqual(result["code"], code)
        self.assertIs(result["ok"], code == "ok")
        self.assertEqual(json.loads(json.dumps(result, allow_nan=False)), result)
        if code != "ok":
            self.assertIsNone(result["data"])

    def prepare(self):
        result = self.interface.prepare_grade_update(self.owner, self.request)
        self.assert_result(result, "ok")
        self.assertTrue(result["data"]["thread_id"])
        self.assertEqual(result["data"]["preview"]["section_id"], 4)
        self.assertEqual(result["data"]["preview"]["current_grade"], "92.00")
        self.assertEqual(result["data"]["preview"]["proposed_grade"], "95")
        self.write.assert_not_called()
        return result["data"]["thread_id"]

    def test_query_returns_english_answer_and_supplies_trusted_context(self):
        self.graph.invoke.return_value = {"messages": [
            ToolMessage(content=json.dumps({
                "ok": True, "code": "ok", "message": "Sections loaded.", "data": []
            }), tool_call_id="sections"),
            AIMessage(content="You have no sections assigned for 1151."),
        ]}
        query = "Show my courses for 1151."
        result = self.interface.query(self.owner, query)
        self.assert_result(result, "ok")
        self.assertEqual(result["data"]["answer"], "You have no sections assigned for 1151.")
        args, kwargs = self.graph.invoke.call_args
        self.assertEqual(args[0]["messages"][0].content, query)
        self.assertEqual(kwargs["context"], InstructorToolContext(self.owner))
        self.write.assert_not_called()

    def test_query_preserves_service_error_and_hides_raw_execution_failure(self):
        self.graph.invoke.return_value = {"messages": [
            ToolMessage(content=json.dumps({
                "ok": False, "code": "forbidden", "message": "Access denied.", "data": None
            }), tool_call_id="roster"),
            AIMessage(content="I cannot access the roster."),
        ]}
        result = self.interface.query(self.owner, "Show students in section 4.")
        self.assert_result(result, "forbidden")
        self.assertEqual(result["message"], "Access denied.")

        self.graph.invoke.return_value = {"messages": [
            ToolMessage(content="Private diagnostic", status="error", tool_call_id="roster")
        ]}
        result = self.interface.query(self.owner, "Show students in section 4.")
        self.assert_result(result, "internal_error")
        self.assertNotIn("Private diagnostic", result["message"])

    def test_prepare_returns_pending_preview_without_write(self):
        self.prepare()

    def test_approval_uses_same_workflow_and_cannot_be_replayed(self):
        thread_id = self.prepare()
        result = self.interface.resume_grade_update(self.owner, thread_id, True)
        self.assert_result(result, "ok")
        self.assertEqual(result["message"], "Grade saved.")
        replay = self.interface.resume_grade_update(self.owner, thread_id, True)
        self.assert_result(replay, "not_found")
        self.write.assert_called_once_with(self.owner, 4, 21, Decimal("95"))

    def test_rejection_ends_request_without_writing(self):
        thread_id = self.prepare()
        result = self.interface.resume_grade_update(self.owner, thread_id, False)
        self.assert_result(result, "ok")
        self.assertEqual(result["message"], "Grade update rejected.")
        self.assert_result(self.interface.resume_grade_update(self.owner, thread_id, True), "not_found")
        self.write.assert_not_called()

    def test_resume_checks_request_owner(self):
        thread_id = self.prepare()
        for principal in (self.other, self.student):
            with self.subTest(principal=principal):
                result = self.interface.resume_grade_update(principal, thread_id, True)
                self.assert_result(result, "forbidden")
        self.assert_result(self.interface.resume_grade_update(self.owner, thread_id, False), "ok")
        self.write.assert_not_called()

    def test_authentication_and_role_checks_cover_all_operations(self):
        for principal, code in ((None, "unauthenticated"), (self.student, "forbidden")):
            with self.subTest(code=code):
                self.assert_result(self.interface.query(principal, "Show my courses."), code)
                self.assert_result(self.interface.prepare_grade_update(principal, self.request), code)
                self.assert_result(self.interface.resume_grade_update(principal, "0" * 32, True), code)
        self.graph.invoke.assert_not_called()
        self.extract.assert_not_called()
        self.write.assert_not_called()

    def test_invalid_or_unknown_confirmation_cannot_write(self):
        thread_id = self.prepare()
        for invalid in ("", "not-a-thread", None):
            with self.subTest(thread_id=invalid):
                self.assert_result(self.interface.resume_grade_update(self.owner, invalid, True), "invalid_input")
        self.assert_result(self.interface.resume_grade_update(self.owner, "0" * 32, True), "not_found")
        self.assert_result(self.interface.resume_grade_update(self.owner, thread_id, "true"), "invalid_input")
        self.assert_result(self.interface.resume_grade_update(self.owner, thread_id, False), "ok")
        self.write.assert_not_called()

    def test_prepare_and_resume_preserve_service_errors(self):
        sections = self.sections.return_value
        self.sections.return_value = Result(False, "forbidden", "Section access denied.", None)
        self.assert_result(self.interface.prepare_grade_update(self.owner, self.request), "forbidden")
        self.sections.return_value = sections
        thread_id = self.prepare()
        self.write.return_value = Result(False, "not_enrolled", "An active enrollment is required.", None)
        self.assert_result(self.interface.resume_grade_update(self.owner, thread_id, True), "not_enrolled")
        self.write.assert_called_once()
