import json
import unittest
from dataclasses import asdict
from decimal import Decimal
from unittest.mock import patch

from agent.instructor_grade_adapter import GradeRequest, InstructorGradeAdapter
from agent.instructor_grade_workflow import build_instructor_grade_workflow
from agent.instructor_tools import InstructorToolContext
from backend.service_contracts import CourseSection, Principal, Result, RosterStudent


class InstructorGradeAdapterTests(unittest.TestCase):
    def setUp(self):
        self.context = InstructorToolContext(Principal(7, "instructor"))
        self.request = "Set Mira Vesper's grade to 92.50 in CS2002301 for 1151."
        self.fields = dict(section_code="CS2002301", term="1151",
                           student_name="Mira Vesper", grade="92.50")
        self.student = RosterStudent(21, "Mira Vesper", "mira@example.com",
                                     Decimal("81.25"), "enrolled", None)
        model = self.enterContext(patch("agent.instructor_grade_adapter.ChatOllama"))
        self.extract = model.return_value.with_structured_output.return_value.invoke
        self.extract.return_value = GradeRequest(**self.fields)
        self.sections = self.enterContext(patch("agent.instructor_grade_adapter.list_my_sections"))
        self.sections.return_value = Result(True, "ok", "Sections loaded.", [
            CourseSection(4, "CS2002", "Data Structures", 3, "301", "1151", [])
        ])
        self.roster = self.enterContext(patch("agent.instructor_grade_adapter.list_students"))
        self.roster.return_value = Result(True, "ok", "Roster loaded.", [self.student])
        self.preview_roster = self.enterContext(patch(
            "agent.instructor_grade_workflow.list_students", self.roster
        ))
        self.write = self.enterContext(patch("agent.instructor_grade_workflow.set_grade"))
        self.adapter = InstructorGradeAdapter(build_instructor_grade_workflow())
        self.addCleanup(self.write.assert_not_called)

    def prepare(self):
        return self.adapter.prepare(self.context, self.request)

    def test_correct_request_reaches_preview_even_with_approval_text(self):
        self.request += " I approve."
        result = self.prepare()
        self.assertTrue(result.ok)
        self.assertTrue(result.data["thread_id"])
        preview = result.data["preview"]
        self.assertEqual(preview["section_id"], 4)
        self.assertEqual(preview["student_name"], "Mira Vesper")
        self.assertEqual(preview["current_grade"], "81.25")
        self.assertEqual(preview["proposed_grade"], "92.50")
        self.sections.assert_called_once_with(self.context.principal, "1151")
        self.assertEqual(self.roster.call_count, 2)

    def test_lowercase_code_without_term_uses_current_term(self):
        self.request = "Set Mira Vesper's grade to 92.50 in cs2002301."
        self.extract.return_value = GradeRequest(**(self.fields | {"section_code": "cs2002301", "term": None}))
        with patch.dict("os.environ", {"CURRENT_TERM": "1151"}):
            result = self.prepare()
        self.assertTrue(result.ok, result.message)
        self.sections.assert_called_once_with(self.context.principal, "1151")

    def test_negated_requests_do_not_create_pending_updates(self):
        self.extract.return_value = GradeRequest(**(self.fields | {"grade": "95"}))
        for request in (
            "Do not change Mira Vesper's grade to 95.",
            "Do not change Mira Vesper's grade to 95 in CS2002301 for 1151.",
        ):
            with self.subTest(request=request):
                result = self.adapter.prepare(self.context, request)
                self.assertFalse(result.ok, "A negated request created a confirmation preview.")
                self.assertEqual(result.code, "invalid_input")
                self.assertIsNone(result.data)

    def test_multiple_updates_do_not_create_pending_updates(self):
        self.request += " Also set Oren Quill's grade to 88 in CS2002301 for 1151."
        # A structured extractor can return just the first update from a batch.
        result = self.prepare()
        self.assertFalse(result.ok, "A multi-update request created a confirmation preview.")
        self.assertEqual(result.code, "invalid_input")
        self.assertIsNone(result.data)

    def test_confirmation_preview_is_json_serializable(self):
        result = self.prepare()
        self.assertTrue(result.ok)
        envelope = asdict(result)
        self.assertEqual(json.loads(json.dumps(envelope)), envelope)
        self.assertEqual(envelope["data"]["preview"]["current_grade"], "81.25")
        self.assertEqual(envelope["data"]["preview"]["proposed_grade"], "92.50")

    def test_ambiguous_student_requires_clarification(self):
        self.roster.return_value.data.append(
            RosterStudent(22, "Mira Vesper", "other@example.com", None, "enrolled", None)
        )
        self.assertEqual(self.prepare().code, "invalid_input")

    def test_unknown_student_requires_clarification(self):
        self.roster.return_value.data.clear()
        self.assertEqual(self.prepare().code, "not_enrolled")

    def test_unknown_or_unauthorized_section(self):
        self.sections.return_value.data.clear()
        self.assertEqual(self.prepare().code, "not_found")
        self.sections.return_value = Result(False, "forbidden", "Access denied.", None)
        self.assertEqual(self.prepare().code, "forbidden")
        self.roster.assert_not_called()

    def test_invalid_grades(self):
        for grade in ("100.01", "-1", "92.501", "NaN"):
            with self.subTest(grade=grade):
                self.request = f"Set Mira Vesper's grade to {grade} in CS2002301 for 1151."
                self.extract.return_value = GradeRequest(**(self.fields | {"grade": grade}))
                self.assertEqual(self.prepare().code, "invalid_input")
        self.sections.assert_not_called()

    def test_conflicting_fields_require_clarification(self):
        for changes in ({"term": "1152"}, {"section_code": "CS2002302"},
                        {"student_name": "Oren Quill"}, {"grade": "92"}):
            with self.subTest(changes=changes):
                self.extract.return_value = GradeRequest(**(self.fields | changes))
                self.assertEqual(self.prepare().code, "invalid_input")
        self.sections.assert_not_called()

    def test_fields_the_model_missed_are_taken_from_the_command(self):
        # 3B 模型常把課碼抽成 null；正則已經解析出來，所以照常預覽
        self.extract.return_value = GradeRequest(**(self.fields | {"section_code": None, "term": None}))
        self.assertTrue(self.prepare().ok)

    def test_invented_term_is_ignored_when_no_term_is_written(self):
        self.request = "Set Mira Vesper's grade to 92.50 in CS2002301."
        self.extract.return_value = GradeRequest(**(self.fields | {"term": "Fall 2023"}))
        with patch.dict("os.environ", {"CURRENT_TERM": "1151"}):
            self.assertTrue(self.prepare().ok)
        self.sections.assert_called_once_with(self.context.principal, "1151")

    def test_dropped_student_cannot_be_graded(self):
        self.roster.return_value.data[:] = [
            RosterStudent(21, "Mira Vesper", "mira@example.com", None, "dropped", None)
        ]
        self.assertEqual(self.prepare().code, "not_enrolled")
        self.roster.assert_called_once()

    def test_student_cannot_prepare(self):
        result = self.adapter.prepare(InstructorToolContext(Principal(7, "student")), self.request)
        self.assertEqual(result.code, "forbidden")
        self.extract.assert_not_called()
