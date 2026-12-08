# Instructor Backend and Agent delivery

## Runtime

Use Python 3.11. These package versions were present in the verified environment:

```text
langchain==1.5.2
langchain-core==1.9.2
langgraph==1.2.25
langchain-ollama==1.2.0
ollama==0.6.5
pydantic==2.14.4
httpx==0.29.0
psycopg==3.3.9
python-dotenv==1.2.4
```

Psycopg needs a working libpq installation or its binary distribution.
Start the local Ollama server with `ollama serve` and make `llama3.2:3b`
available. The backend uses the existing PostgreSQL 14 project schema in
`public`. Configure `DATABASE_URL` privately in the environment or a project-root
`.env`. The environment takes precedence. The configured account needs read
access to the instructor service tables and permission to update enrollment
grades and acquire the grading transaction's row locks. No database bootstrap
scripts, credentials, or model files are supplied.

## Integration

Merge the archive paths into the teammate's repository and run from that
project root. Instantiate one interface per backend process:

```python
from agent.instructor_interface import InstructorAgentInterface
from backend.service_contracts import Principal

agent = InstructorAgentInterface()

def query(principal: Principal, message: str) -> dict:
    return agent.query(principal, message)

def prepare(principal: Principal, message: str) -> dict:
    return agent.prepare_grade_update(principal, message)

def confirm(principal: Principal, thread_id: str, approved: bool) -> dict:
    return agent.resume_grade_update(principal, thread_id, approved)
```

Construct `Principal` from the authenticated account in the Web backend.
Do not accept identity or role from request text, request body fields, or model
output. The query is read-only. A successful grade preparation returns a
preview and thread ID. Display the preview and accept an explicit Approve or
Reject action. Authenticate again and verify the pending request belongs to
that instructor before calling `confirm` with a literal boolean.

Keep thread IDs server-side when practical, associate them with their owners,
and treat any client-visible ID as an opaque lookup key. A thread ID grants
no authority. Do not interpret approval text as a confirmation, and handle
completed or replayed IDs as unavailable. The workflow rechecks ownership and
the grading service revalidates enrollment and instructor assignment.

`InMemorySaver` is development-only. Use one serving process and reuse the same
interface for preparation and resumption. Pending checkpoints disappear on
restart and are not shared by independent workers. Saving thread IDs alone
does not make checkpoints durable. The interface methods are synchronous.

## Shared files to merge manually

- `backend/service_contracts.py`: retain the teammate's existing contracts and
  reconcile `Principal`, `Result`, `ResultCode`, `CourseSection`, `MeetingSchedule`,
  `RosterStudent`, and the roster status/filter types. Check the instructor
  protocol signatures, including `list_my_sections` and the roster status
  parameter. Keep result codes and dataclass fields compatible across callers.
- `database/db_connection.py`: keep the team's configuration and secret
  handling. Verify the connector returns Psycopg 3 dict rows, supports
  parameterized execution and proper transaction commit or rollback, and
  honors the project's connection settings.
- `docs/service_contract.md`: integrate the instructor operations and
  authorization, result, and locking rules into the team's shared documentation.

Reconcile runtime package versions with the teammate's dependency manifest.
See `docs/instructor_agent_integration.md` for detailed usage and limitations.
The bundled adapter, workflow, and interface tests mock writes. The tool
integration suite uses read-only PostgreSQL access and expects existing seed
fixtures. The live grade-write integration suite is outside this delivery.
