"""Synchronous instructor agent interface for an authenticated Web backend."""

import json
import re
from dataclasses import asdict
from typing import Any, get_args

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from agent.instructor_grade_adapter import InstructorGradeAdapter
from agent.instructor_grade_workflow import _check_instructor, build_instructor_grade_workflow
from agent.instructor_graph import build_instructor_graph
from agent.instructor_tools import InstructorToolContext
from backend.service_contracts import Principal, Result, ResultCode


def _failure(code: ResultCode, message: str) -> dict[str, Any]:
    return asdict(Result(False, code, message, None))


class InstructorAgentInterface:
    """Reuse one instance per development backend process."""

    def __init__(self):
        self._graph = build_instructor_graph()
        self._workflow = build_instructor_grade_workflow()
        self._adapter = InstructorGradeAdapter(self._workflow)

    def query(self, principal: Principal | None, message: str) -> dict[str, Any]:
        """Run the read-only graph for one English request."""
        context = InstructorToolContext(principal)
        error = _check_instructor(context)
        if error is not None:
            return asdict(error)
        if not isinstance(message, str) or not message.strip():
            return _failure("invalid_input", "Enter an English instructor query.")

        try:
            messages = self._graph.invoke(
                {"messages": [HumanMessage(content=message)]}, context=context
            )["messages"]
            for item in messages:
                if not isinstance(item, ToolMessage):
                    continue
                if item.status != "success":
                    return _failure("internal_error", "An instructor lookup failed.")
                result = json.loads(item.content)
                if (
                    not isinstance(result, dict)
                    or type(result.get("ok")) is not bool
                    or result.get("code") not in get_args(ResultCode)
                    or not isinstance(result.get("message"), str)
                    or "data" not in result
                ):
                    return _failure("internal_error", "An instructor lookup returned an invalid result.")
                if not result["ok"]:
                    return _failure(result["code"], result["message"])

            final = messages[-1]
            if isinstance(final, AIMessage) and not final.tool_calls and final.text.strip():
                answer = str(final.text)
                return asdict(Result(True, "ok", answer, {"answer": answer}))
        except Exception:
            # Do not pass dependency exceptions or raw tool errors to Web clients.
            return _failure("internal_error", "Unable to complete the instructor query.")
        return _failure("internal_error", "The instructor agent did not return an answer.")

    def prepare_grade_update(self, principal: Principal | None, message: str) -> dict[str, Any]:
        """Return a pending preview for explicit confirmation in the backend."""
        context = InstructorToolContext(principal)
        error = _check_instructor(context)
        if error is not None:
            return asdict(error)
        try:
            return asdict(self._adapter.prepare(context, message))
        except Exception:
            return _failure("internal_error", "Unable to prepare the grade update.")

    def resume_grade_update(
        self, principal: Principal | None, thread_id: str, approved: bool
    ) -> dict[str, Any]:
        """Resume through the workflow's locked ownership and pending-state checks."""
        context = InstructorToolContext(principal)
        error = _check_instructor(context)
        if error is not None:
            return asdict(error)
        if not isinstance(thread_id, str) or not re.fullmatch(r"[0-9a-f]{32}", thread_id):
            return _failure("invalid_input", "A valid confirmation thread ID is required.")
        if type(approved) is not bool:
            return _failure("invalid_input", "A boolean decision is required.")
        try:
            return asdict(self._workflow.resume(context, thread_id, approved))
        except Exception:
            return _failure("internal_error", "Unable to confirm the grade update outcome.")
