"""獨立的 Instructor Agent 路由，由 Web application 掛載。"""

from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, StrictBool, StrictStr

from agent.instructor_interface import InstructorAgentInterface
from backend.instructor_web import InstructorSessions
from backend.service_contracts import Principal, Result


class MessageBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: StrictStr


class DecisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approved: StrictBool


def create_instructor_agent_router(
    require_user: Callable[[Request], Principal],
    respond: Callable[[Result], JSONResponse],
    sessions: InstructorSessions | None = None,
    *,
    interface: InstructorAgentInterface | None = None,
) -> APIRouter:
    """使用應用程式既有的 session 驗證與 Result 回應格式，每個 process 掛載一次。"""

    class InstructorAgentRoute(APIRoute):
        def get_route_handler(self) -> Callable:
            handler = super().get_route_handler()

            async def handle(request: Request) -> Response:
                try:
                    return await handler(request)
                except RequestValidationError:
                    return respond(Result(False, "invalid_input", "Invalid request.", None))

            return handle

    router = APIRouter(prefix="/instructor-agent", tags=["instructor"], route_class=InstructorAgentRoute)
    if interface is None:
        interface = InstructorAgentInterface()
    SessionPrincipal = Annotated[Principal, Depends(require_user)]
    ThreadId = Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")]

    @router.post("/query")
    def query(body: MessageBody, principal: SessionPrincipal) -> JSONResponse:
        return respond(Result(**interface.query(principal, body.message)))

    @router.post("/grade-updates/prepare")
    def prepare_grade_update(request: Request, body: MessageBody, principal: SessionPrincipal) -> JSONResponse:
        if sessions is None or principal.role != "instructor":
            return respond(Result(**interface.prepare_grade_update(principal, body.message)))
        state = sessions.get(request)
        if state is None:
            return respond(Result(False, "unauthenticated", "Please log in.", None))
        result = Result(**interface.prepare_grade_update(principal, body.message))
        with state.lock:
            if not state.is_active():
                return respond(Result(False, "unauthenticated", "Please log in.", None))
            if result.ok:
                state.pending.add(result.data["thread_id"])
        return respond(result)

    @router.post("/grade-updates/{thread_id}/confirm")
    def confirm_grade_update(
        request: Request, thread_id: ThreadId, body: DecisionBody, principal: SessionPrincipal,
    ) -> JSONResponse:
        if sessions is None or principal.role != "instructor":
            return respond(Result(**interface.resume_grade_update(principal, thread_id, body.approved)))
        state = sessions.get(request)
        if state is None:
            return respond(Result(False, "unauthenticated", "Please log in.", None))
        with state.lock:
            if not state.is_active():
                return respond(Result(False, "unauthenticated", "Please log in.", None))
            if thread_id not in state.pending:
                return respond(Result(False, "not_found", "No pending grade update was found.", None))
            state.pending.remove(thread_id)
            return respond(Result(**interface.resume_grade_update(principal, thread_id, body.approved)))

    return router
