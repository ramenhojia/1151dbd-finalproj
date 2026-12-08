# Course service contract

The interfaces in [service_contracts.py](../backend/service_contracts.py) target Python 3.11, Psycopg 3, and the PostgreSQL schema in [database/schema.sql](../database/schema.sql), which is the source of truth for table and column names. Terms use the `1151` format (academic year + semester).

## Authentication and permissions

Web handlers and LangGraph tools construct `Principal` from trusted authentication context. Its integer `user_id` identifies `users.user_id`, and its role comes from the authenticated account. Services resolve the relevant student or instructor profile by `user_id`. Caller input supplies operation arguments, while authentication supplies identity and role.

| Operation | Permission and result |
| --- | --- |
| `search_courses(principal, keyword, term)` | Authenticated students and instructors can search sections by course code or title in the specified term. |
| `add_course(principal, section_id)` | Students add sections to their own registration. Returns `section_id`, `total_credits` for active enrollments in the term after the add, and `status` set to `enrolled`. |
| `drop_course(principal, section_id)` | Students drop their own active enrollment. |
| `list_my_courses(principal, term)` | Students list their active enrollments and grades for the specified term. |
| `list_my_sections(principal, term)` | Instructors list sections assigned to them in the specified term, with course details and all meeting schedules. |
| `list_students(principal, section_id, status="enrolled")` | The assigned instructor lists enrollments filtered by `enrolled`, `dropped`, or `all`. |
| `set_grade(principal, section_id, student_id, grade)` | The assigned instructor sets a grade for an actively enrolled student in that section. |

Section and student IDs are positive integers within the PostgreSQL `INTEGER` range. Terms are nonempty strings of up to 20 characters and match `sections.term` exactly. Grades use finite `Decimal` values from 0 to 100 inclusive with at most two decimal places. A missing grade is represented as null in list results.

## Result envelope

Every response has `ok`, `code`, `message`, and `data`. Success uses `ok=true` and `code="ok"`. List and search operations return arrays, including an empty array when no rows match. Successful adds return registration data. Drops, grade updates, and errors return null data. Callers branch on `code` and can display `message`, which excludes credentials and raw database errors. JSON adapters encode decimals as strings to preserve precision.

Course search is read-only and matches a literal case-insensitive substring of the course code or title. An empty keyword returns all sections in the required term. Each result includes `section_id`, `course_code`, `title`, `credits`, `section_number`, `term`, and `schedules`. Each meeting includes `day_of_week` (1–7), `start_time`, and `end_time`. JSON adapters encode meeting times as ISO 8601 local time strings.

Roster entries contain `student_id`, `name`, `email`, `grade`, `status`, and `dropped_at`. The `all` filter includes both enrollment statuses. `dropped_at` is null for active registrations and an ISO 8601 timestamp with an offset in JSON for dropped registrations. Grading remains limited to active enrollments even when the roster includes dropped students.

| Code | HTTP | Meaning |
| --- | --- | --- |
| `ok` | 200 | Operation succeeded. |
| `unauthenticated` | 401 | Authentication is missing or invalid. |
| `forbidden` | 403 | Role, profile, or section ownership does not permit the operation. |
| `invalid_input` | 400 | An ID, term, grade, or enrollment status filter is invalid. |
| `not_found` | 404 | A requested section or student does not exist. |
| `already_enrolled` | 409 | The student is already enrolled in the requested section. |
| `not_enrolled` | 409 | Dropping or grading requires an active enrollment. |
| `duplicate_course` | 409 | The student is actively enrolled in another section of the same course and term. |
| `credit_limit` | 409 | Adding the section would exceed 18 credits in the term. |
| `schedule_conflict` | 409 | The section overlaps an active section in the same term. |
| `retryable_conflict` | 503 | A transient database conflict prevented completion after bounded retries. |
| `internal_error` | 500 | An unexpected failure prevented completion. |

## Registration rules

- Count only active (`enrolled`) rows in the target term. After an add, the total must be at most 18 credits, with at most one active section per course.
- Compare each meeting of the requested section with meetings of the student's active sections in the same term. Meetings on the same day conflict when each starts before the other ends. Back-to-back meetings are allowed.
- Dropping updates the enrollment to `dropped` and sets `dropped_at` to the current timestamp. The existing row and grade are retained while dropped.
- Re-enrollment runs the same checks as a new add. It updates the existing student-section row to `enrolled`, clears `dropped_at` and the previous grade, and refreshes `enrolled_at`.

## Transactions and locking

Each mutation uses one transaction for authorization, checks, and writes. Commit only after all checks and writes succeed. Roll back on failure. Use PostgreSQL `READ COMMITTED` and acquire a `FOR UPDATE` lock on the student's profile row before reading enrollment state for any mutation. This serializes competing requests for that student, including first-time adds to different sections. All enrollment writers must follow the same lock order, taking the student lock before any enrollment row lock.

Mutations take a shared row lock on the target section while checking its term or instructor assignment. Course, section, and schedule metadata are read-only through the first-version application. Any future metadata editing must coordinate with enrollment transactions so that course credits, section assignments, terms, and meeting schedules remain stable through commit. Retry deadlocks and serialization failures with bounded retries of the whole transaction, then return `retryable_conflict` if they persist. List and search operations use a single query or a consistent read snapshot for authorization and results.

## Web and LangGraph integration

Web handlers and LangGraph tools call the same `CourseService` interface with a server-provided principal. The service owns authorization and registration rules. The Web adapter maps result codes to HTTP status codes and returns the envelope as JSON. LangGraph tools expose the same envelope to their callers and obtain the principal from trusted runtime context outside the model-supplied arguments.

## Proposed REST endpoints

| Method | Path | Inputs | Service |
| --- | --- | --- | --- |
| GET | `/api/courses?q=&term=` | Optional `q` keyword and required `term` query parameter | `search_courses` |
| POST | `/api/me/enrollments/{section_id}` | Section ID from the path | `add_course` |
| DELETE | `/api/me/enrollments/{section_id}` | Section ID from the path | `drop_course` |
| GET | `/api/me/courses?term={term}` | Required term query parameter | `list_my_courses` |
| GET | `/api/me/sections?term=1151` | Required term query parameter | `list_my_sections` |
| GET | `/api/sections/{section_id}/students?status=all` | Section ID from the path and optional `status` query parameter, defaulting to `enrolled` | `list_students` |
| PUT | `/api/sections/{section_id}/students/{student_id}/grade` | Section and student IDs from the path and a decimal string in the JSON `grade` field | `set_grade` |
