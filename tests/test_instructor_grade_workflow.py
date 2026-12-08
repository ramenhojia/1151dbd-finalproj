import unittest
from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import patch

from agent.instructor_grade_workflow import build_instructor_grade_workflow
from agent.instructor_tools import InstructorToolContext
from backend.service_contracts import Principal, Result, RosterStudent


class InstructorGradeWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.workflow = build_instructor_grade_workflow()
        self.owner = InstructorToolContext(Principal(10, "instructor"))
        self.roster = self.enterContext(patch("agent.instructor_grade_workflow.list_students"))
        self.write = self.enterContext(patch("agent.instructor_grade_workflow.set_grade"))
        self.roster.return_value = Result(True, "ok", "Roster loaded.", [
            RosterStudent(21, "Mira Vesper", "mira@example.com", Decimal("81.25"), "enrolled", None)
        ])
        self.write.return_value = Result(True, "ok", "Grade saved.", None)

    def propose(self):
        return self.workflow.propose(self.owner, 4, 21, "92.50")

    def test_preview_pauses_without_writing(self):
        thread_id, preview = self.propose()
        second_id, _ = self.propose()
        self.assertNotEqual(thread_id, second_id)
        self.assertEqual(preview["section_id"], 4)
        self.assertEqual(preview["student_name"], "Mira Vesper")
        self.assertEqual(preview["current_grade"], "81.25")
        self.assertEqual(preview["proposed_grade"], "92.50")
        self.write.assert_not_called()

    def test_rejection_never_writes(self):
        thread_id, _ = self.propose()
        result = self.workflow.resume(self.owner, thread_id, False)
        self.assertTrue(result.ok)
        self.assertEqual(self.workflow.resume(self.owner, thread_id, True).code, "not_found")
        self.write.assert_not_called()

    def test_approval_writes_once(self):
        thread_id, _ = self.propose()
        self.assertEqual(self.workflow.resume(self.owner, thread_id, True), self.write.return_value)
        self.assertEqual(self.workflow.resume(self.owner, thread_id, True).code, "not_found")
        self.write.assert_called_once_with(self.owner.principal, 4, 21, Decimal("92.50"))
        self.roster.assert_called_once_with(self.owner.principal, 4)

    def test_unauthorized_or_mismatched_identity_cannot_approve(self):
        thread_id, _ = self.propose()
        for context, code in [
            (None, "unauthenticated"),
            (InstructorToolContext(Principal(10, "student")), "forbidden"),
            (InstructorToolContext(Principal(11, "instructor")), "forbidden"),
        ]:
            with self.subTest(context=context):
                self.assertEqual(self.workflow.resume(context, thread_id, True).code, code)
        self.write.assert_not_called()

    def test_non_boolean_approval_cannot_write(self):
        thread_id, _ = self.propose()
        self.assertEqual(self.workflow.resume(self.owner, thread_id, "true").code, "invalid_input")
        self.write.assert_not_called()

    def test_invalid_grades_are_rejected(self):
        for grade in ("NaN", "Infinity", "-0.01", "100.01", "92.501", "abc", 92):
            with self.subTest(grade=grade):
                _, result = self.workflow.propose(self.owner, 4, 21, grade)
                self.assertEqual(result.code, "invalid_input")
        self.roster.assert_not_called()
        self.write.assert_not_called()

    def test_dropped_students_are_rejected(self):
        self.roster.return_value.data[:] = [
            RosterStudent(21, "Mira Vesper", "mira@example.com", None, "dropped",
                          datetime(2026, 12, 1, tzinfo=timezone.utc))
        ]
        _, result = self.propose()
        self.assertEqual(result.code, "not_enrolled")
        self.write.assert_not_called()

    def test_roster_authorization_error_is_preserved(self):
        self.roster.return_value = Result(False, "forbidden", "Access denied.", None)
        _, result = self.propose()
        self.assertEqual(result, self.roster.return_value)
        self.write.assert_not_called()

    def test_write_revalidation_error_is_preserved(self):
        self.write.return_value = Result(False, "not_enrolled", "An active enrollment is required.", None)
        thread_id, _ = self.propose()
        self.assertEqual(self.workflow.resume(self.owner, thread_id, True), self.write.return_value)
        self.write.assert_called_once()
