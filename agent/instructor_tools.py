from dataclasses import asdict, dataclass
from datetime import datetime, time
from decimal import Decimal
import json
from typing import Any

from langchain.tools import ToolRuntime, tool

from backend import instructor_service
from backend.service_contracts import Principal, Result, RosterStatusFilter


@dataclass(frozen=True, slots=True)
class InstructorToolContext:
    """Supply this context from server-side authentication for each invocation."""

    principal: Principal


def _encode_value(value: object) -> str:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (datetime, time)):
        return value.isoformat()
    raise TypeError(f"Unsupported result value type: {type(value).__name__}")


def _serialize(result: Result[Any]) -> dict[str, Any]:
    return json.loads(json.dumps(asdict(result), default=_encode_value))


@tool
def list_my_sections(term: str, runtime: ToolRuntime[InstructorToolContext]) -> dict[str, Any]:
    """List the authenticated instructor's assigned sections and schedules for a term."""
    context = runtime.context
    if not isinstance(context, InstructorToolContext):
        return _serialize(Result(False, "unauthenticated", "Authentication is required.", None))
    return _serialize(instructor_service.list_my_sections(context.principal, term))


@tool
def list_students(
    section_code: str,
    runtime: ToolRuntime[InstructorToolContext],
    status: RosterStatusFilter = "enrolled",
) -> dict[str, Any]:
    """List a section's roster by its full course code (for example CS1012701) and status: enrolled, dropped, or all."""
    context = runtime.context
    if not isinstance(context, InstructorToolContext):
        return _serialize(Result(False, "unauthenticated", "Authentication is required.", None))
    # 老師打的是完整課碼，先換成 section_id；是不是這班的老師由 list_students 檢查
    found = instructor_service.find_section_id(context.principal, section_code)
    if not found.ok:
        return _serialize(found)
    return _serialize(instructor_service.list_students(context.principal, found.data, status))
