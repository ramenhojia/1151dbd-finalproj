"""Local human approval workflow for instructor grade updates.

The Web backend must authenticate and authorize every resume request and supply
a trusted context. Keep the thread ID server-side or treat it only as a lookup
key. Each proposal gets a new thread ID. In-memory checkpoints are process-local
and are lost on restart.
"""

from dataclasses import asdict
from decimal import Decimal, InvalidOperation
from threading import Lock
from typing import TypedDict
from uuid import uuid4

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command, interrupt

from agent.instructor_tools import InstructorToolContext
from backend.instructor_service import list_students, set_grade
from backend.service_contracts import Principal, Result


class GradePreview(TypedDict):
    section_id: int
    student_name: str
    current_grade: str | None
    proposed_grade: str
    message: str


class GradeState(TypedDict, total=False):
    section_id: int
    student_id: int
    grade: str
    owner_id: int
    preview: GradePreview
    result: dict


def _check_instructor(context: InstructorToolContext) -> Result[None] | None:
    principal = context.principal if isinstance(context, InstructorToolContext) else None
    if (
        not isinstance(principal, Principal)
        or type(principal.user_id) is not int
        or not 1 <= principal.user_id <= 2_147_483_647
    ):
        return Result(False, "unauthenticated", "Authentication is required.", None)
    if principal.role != "instructor":
        return Result(False, "forbidden", "Instructor access is required.", None)
    return None


def _prepare(state: GradeState, runtime: Runtime[InstructorToolContext]) -> GradeState:
    context = runtime.context
    error = _check_instructor(context)
    if error is not None:
        return {"result": asdict(error)}

    section_id, student_id = state["section_id"], state["student_id"]
    if any(type(value) is not int or not 1 <= value <= 2_147_483_647
           for value in (section_id, student_id)):
        return {"result": asdict(Result(False, "invalid_input", "Invalid section or student ID.", None))}

    try:
        grade = Decimal(state["grade"]) if isinstance(state["grade"], str) else None
    except InvalidOperation:
        grade = None
    if (
        grade is None or not grade.is_finite()
        or not 0 <= grade <= 100 or grade.as_tuple().exponent < -2
    ):
        return {"result": asdict(Result(
            False, "invalid_input", "Provide a decimal string from 0 to 100 with at most two decimal places.", None
        ))}

    roster = list_students(context.principal, section_id)
    if not roster.ok:
        return {"result": asdict(roster)}
    student = next((row for row in roster.data or []
                    if row.student_id == student_id and row.status == "enrolled"), None)
    if student is None:
        return {"result": asdict(Result(False, "not_enrolled", "An active enrollment is required.", None))}

    return {
        "owner_id": context.principal.user_id,
        "preview": {
            "section_id": section_id,
            "student_name": student.name,
            "current_grade": str(student.grade) if student.grade is not None else None,
            "proposed_grade": str(grade),
            "message": "Confirm this grade update for the student and section shown.",
        },
    }


def _confirm(state: GradeState, runtime: Runtime[InstructorToolContext]) -> GradeState:
    approved = interrupt(state["preview"])
    context = runtime.context
    error = _check_instructor(context)
    if error is not None:
        return {"result": asdict(error)}
    if context.principal.user_id != state["owner_id"]:
        return {"result": asdict(Result(False, "forbidden", "Only the request owner may respond.", None))}
    if approved is False:
        return {"result": asdict(Result(True, "ok", "Grade update rejected.", None))}
    if approved is not True:
        return {"result": asdict(Result(False, "invalid_input", "A boolean decision is required.", None))}

    result = set_grade(
        context.principal, state["section_id"], state["student_id"],
        Decimal(state["preview"]["proposed_grade"]),
    )
    return {"result": asdict(result)}


class InstructorGradeWorkflow:
    """Use propose and resume as the authenticated server-side entry points."""

    def __init__(self):
        builder = StateGraph(GradeState, context_schema=InstructorToolContext)
        builder.add_node("prepare", _prepare)
        builder.add_node("confirm", _confirm)
        builder.add_edge(START, "prepare")
        builder.add_conditional_edges("prepare", lambda state: "confirm" if "preview" in state else END)
        builder.add_edge("confirm", END)
        self._graph = builder.compile(checkpointer=InMemorySaver())
        self._resume_lock = Lock()

    def propose(
        self, context: InstructorToolContext, section_id: int, student_id: int, grade: str
    ) -> tuple[str, GradePreview | Result[None]]:
        """Return a fresh thread ID and either a confirmation preview or an error."""
        thread_id = uuid4().hex
        outcome = self._graph.invoke(
            {"section_id": section_id, "student_id": student_id, "grade": grade},
            {"configurable": {"thread_id": thread_id}},
            context=context,
        )
        if outcome.get("__interrupt__"):
            return thread_id, outcome["__interrupt__"][0].value
        return thread_id, Result(**outcome["result"])

    def resume(self, context: InstructorToolContext, thread_id: str, approved: bool) -> Result[None]:
        """Resolve a pending request exactly once per running workflow instance."""
        error = _check_instructor(context)
        if error is not None:
            return error
        if type(approved) is not bool:
            return Result(False, "invalid_input", "A boolean decision is required.", None)

        config = {"configurable": {"thread_id": thread_id}}
        with self._resume_lock:
            pending = self._graph.get_state(config)
            if pending.next != ("confirm",):
                return Result(False, "not_found", "No pending grade update was found.", None)
            if pending.values["owner_id"] != context.principal.user_id:
                return Result(False, "forbidden", "Only the request owner may respond.", None)
            outcome = self._graph.invoke(Command(resume=approved), config, context=context)
        return Result(**outcome["result"])


def build_instructor_grade_workflow() -> InstructorGradeWorkflow:
    return InstructorGradeWorkflow()
