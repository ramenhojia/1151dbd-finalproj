import json
import unittest

from langchain_core.messages import AIMessage, ToolMessage
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode

from agent.instructor_tools import InstructorToolContext, list_my_sections, list_students
from backend.service_contracts import Principal
from database.db_connection import get_connection


class InstructorToolIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with get_connection() as connection:
            connection.execute("SET TRANSACTION READ ONLY")
            assigned = connection.execute(
                """
                SELECT i.user_id
                FROM public.sections AS sec
                JOIN public.section_instructors AS si ON si.section_id = sec.section_id
                JOIN public.instructors AS i ON i.instructor_id = si.instructor_id
                WHERE sec.section_id = %s AND sec.term = %s
                ORDER BY i.user_id
                LIMIT 1
                """,
                (1, "1151"),
            ).fetchone()
            if assigned is None:
                raise AssertionError("Fixture missing: section 1 in 1151.")
            cls.section_code = connection.execute(
                "SELECT section_code FROM public.sections WHERE section_id = 1"
            ).fetchone()["section_code"]
            other = connection.execute(
                "SELECT user_id FROM public.instructors WHERE user_id <> %s "
                "ORDER BY user_id LIMIT 1",
                (assigned["user_id"],),
            ).fetchone()
            student = connection.execute(
                "SELECT user_id FROM public.students ORDER BY student_id LIMIT 1"
            ).fetchone()
        if other is None or student is None:
            raise AssertionError("Fixtures require another instructor and a student.")

        cls.assigned = Principal(assigned["user_id"], "instructor")
        cls.other = Principal(other["user_id"], "instructor")
        cls.student = Principal(student["user_id"], "student")

        builder = StateGraph(MessagesState, context_schema=InstructorToolContext)
        builder.add_node("tools", ToolNode([list_my_sections, list_students], handle_tool_errors=True))
        builder.add_edge(START, "tools")
        builder.add_edge("tools", END)
        cls.graph = builder.compile()

    def invoke_tool(self, principal, name, args, expected_code):
        tool_call_id = "instructor-tool-test"
        result = self.graph.invoke(
            {"messages": [AIMessage(content="", tool_calls=[
                {"name": name, "args": args, "id": tool_call_id}
            ])]},
            context=InstructorToolContext(principal=principal),
        )
        messages = [message for message in result["messages"] if isinstance(message, ToolMessage)]
        self.assertEqual(len(messages), 1)
        message = messages[0]
        self.assertEqual(message.tool_call_id, tool_call_id)
        self.assertEqual(message.name, name)
        self.assertEqual(message.status, "success", f"ToolMessage execution error: {message.content}")
        envelope = json.loads(message.content)
        self.assertIsInstance(envelope, dict)
        self.assertEqual(set(envelope), {"ok", "code", "message", "data"})
        self.assertEqual(envelope["code"], expected_code, envelope["message"])
        self.assertIs(envelope["ok"], expected_code == "ok")
        self.assertIsInstance(envelope["message"], str)
        self.assertTrue(envelope["message"])
        if expected_code != "ok":
            self.assertIsNone(envelope["data"])
        return envelope["data"]

    def test_assigned_instructor_lists_sections(self):
        sections = self.invoke_tool(self.assigned, "list_my_sections", {"term": "1151"}, "ok")
        self.assertIsInstance(sections, list)
        self.assertIn(1, {section["section_id"] for section in sections})
        self.assertTrue(all(section["term"] == "1151" for section in sections))

    def test_assigned_instructor_lists_all_roster_statuses(self):
        roster = self.invoke_tool(self.assigned, "list_students", {"section_code": self.section_code, "status": "all"}, "ok")
        self.assertIsInstance(roster, list)
        statuses = {student["student_id"]: student["status"] for student in roster}
        self.assertEqual(statuses.get(1), "enrolled")
        self.assertEqual(statuses.get(2), "dropped")

    def test_other_instructor_cannot_view_roster(self):
        self.invoke_tool(self.other, "list_students", {"section_code": self.section_code, "status": "all"}, "forbidden")

    def test_student_cannot_list_instructor_sections(self):
        self.invoke_tool(self.student, "list_my_sections", {"term": "1151"}, "forbidden")


if __name__ == "__main__":
    unittest.main()
