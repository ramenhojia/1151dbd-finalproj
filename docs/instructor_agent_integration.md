# Instructor Agent backend integration

Create one `InstructorAgentInterface` at backend process startup. It reuses a read-only graph and a grade adapter, each with its existing Ollama model, plus one grade confirmation workflow. Preparing and resuming must reach that same workflow instance.

## Python usage

Instantiate the interface once. Pass a `Principal` derived by the backend from the current authenticated account on every operation. The backend resolves the integer `user_id` and role from trusted authentication data. Never construct a principal from request text, model output, or identity fields submitted by a client.

```python
from agent.instructor_interface import InstructorAgentInterface
from backend.service_contracts import Principal

instructor_agent = InstructorAgentInterface()


def query_for_instructor(principal: Principal, message: str) -> dict:
    return instructor_agent.query(principal, message)


def prepare_for_instructor(principal: Principal, message: str) -> dict:
    return instructor_agent.prepare_grade_update(principal, message)


def confirm_for_instructor(
    principal: Principal, thread_id: str, approved: bool
) -> dict:
    return instructor_agent.resume_grade_update(principal, thread_id, approved)
```

For example, call `query_for_instructor(principal, "Show my courses for 1151.")` to get an English answer in `data["answer"]`. Call `prepare_for_instructor(principal, "Change Mira Vesper's grade to 95 in CS2002 section 301 for 1151.")` to get `data["preview"]` and `data["thread_id"]`. Display the preview and offer separate Approve and Reject controls. After authenticating the user again, call `confirm_for_instructor(principal, thread_id, True)` for approval or `confirm_for_instructor(principal, thread_id, False)` for rejection.

All operations return JSON-serializable dictionaries with `ok`, `code`, `message`, and `data`. Successful confirmation or rejection returns null data. Treat a successful preparation as pending. Grade text, including “I approve,” has no effect on authorization. The read-only graph exposes only instructor lookup tools.

## Pending requests

Keep pending thread IDs server-side where practical and bind each ID to its authenticated owner. If you return an ID to a client, use it only as an opaque lookup key. For every resume request, authenticate the caller, verify their instructor role and ownership of that pending request, and accept a literal boolean from the explicit confirmation action. The workflow also verifies ownership and pending state under its resume lock. The grading service rechecks section ownership and active enrollment on approval.

Malformed IDs or decisions return `invalid_input`. A well-formed ID with no pending checkpoint, including a completed or replayed request, returns `not_found`. A different instructor attempting to resolve a pending request receives `forbidden`. Preserve existing service error codes when mapping results to the backend's responses. If a dependency error leaves the outcome uncertain, check the stored grade before asking the instructor to start over.

`InMemorySaver` is development-only. Pending requests disappear on process restart and are inaccessible to independent Web workers. Persisting a thread ID in the Web backend alone does not persist the checkpoint. Use a single serving process for this integration. A multi-worker deployment needs shared durable checkpoint storage and coordinated resumption.

## Runtime

Use the project's Python 3.11 environment with LangChain, LangGraph, langchain-ollama, the Ollama Python client, HTTPX, Pydantic, Psycopg 3, and python-dotenv. Start the local Ollama server with `ollama serve` if it is not already running, and ensure `llama3.2:3b` is available. Configure PostgreSQL through the existing `get_connection()` setup. The interface methods are synchronous and can block during local inference or database access. In an async backend, run them in a worker thread.

Reusing the interface avoids creating Ollama clients on every request. The installed `ChatOllama` exposes no public close method, and the existing builders own the models internally. The interface leaves their lifecycle alone to avoid closing private sockets while a request is active.
