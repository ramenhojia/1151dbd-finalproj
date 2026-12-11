import unittest
from contextlib import contextmanager
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from backend import app as web, instructor_service
from backend.service_contracts import Principal, Result


class AuthorizationCodeRouteTests(unittest.TestCase):
    url = "/sections/4/auth-codes"
    teacher = Principal(7, "instructor")

    def setUp(self):
        self.enterContext(patch("psycopg.connect", side_effect=AssertionError("Database access is forbidden")))
        self.client = self.enterContext(TestClient(web.app, follow_redirects=False))
        self.addCleanup(self.client.get, "/logout")

    def login(self, principal):
        with patch.object(web.auth_service, "authenticate", return_value=Result(True, "ok", "", principal)):
            response = self.client.post("/login", data={"Username": "mock-user", "Password": "mock-password"})
        self.assertEqual(response.status_code, 303)

    def test_anonymous_and_student_cannot_list_or_issue(self):
        self.assertEqual(self.client.get(self.url).status_code, 401)
        self.assertEqual(self.client.post(self.url, json={"count": 1}).status_code, 401)
        self.login(Principal(20, "student"))
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.post(self.url, json={"count": 1}).status_code, 403)

    def test_list_and_issue_use_the_session_principal(self):
        self.login(self.teacher)
        with patch.object(instructor_service, "list_auth_codes", return_value=Result(True, "ok", "", [])) as listing:
            response = self.client.get(self.url)
        listing.assert_called_once_with(self.teacher, 4)
        self.assertEqual(response.json()["data"], [])
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        with patch.object(instructor_service, "issue_auth_codes", return_value=Result(True, "ok", "", ["DEMO2345"])) as issue:
            response = self.client.post(self.url, json={"count": 1, "user_id": 999})
            self.assertEqual(response.json()["data"], ["DEMO2345"])
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            issue.assert_called_once_with(self.teacher, 4, 1)

    def test_out_of_range_and_non_integer_counts_are_rejected_before_issuance(self):
        self.login(self.teacher)
        with patch.object(instructor_service, "issue_auth_codes") as issue:
            for value in (0, 11, True, "1", 1.5):
                with self.subTest(value=value):
                    self.assertEqual(self.client.post(self.url, json={"count": value}).status_code, 422)
        issue.assert_not_called()


class AuthorizationCodeServiceTests(unittest.TestCase):
    teacher = Principal(7, "instructor")

    @contextmanager
    def database(self, *results):
        connection = Mock()
        connection.execute.side_effect = results
        with patch.object(instructor_service, "get_connection", return_value=context_for(connection)):
            yield connection

    def test_other_instructor_cannot_read_or_insert_codes(self):
        for action in (
            lambda: instructor_service.list_auth_codes(self.teacher, 4),
            lambda: instructor_service.issue_auth_codes(self.teacher, 4, 1),
        ):
            with self.database(Mock(**{"fetchone.return_value": (1,)}), Mock(**{"fetchone.return_value": None})) as db:
                self.assertEqual(action().code, "forbidden")
                self.assertEqual(db.execute.call_count, 2)

    def test_unused_limit_stops_insert(self):
        with self.database(
            Mock(**{"fetchone.return_value": (1,)}),
            Mock(**{"fetchone.return_value": {"instructor_id": 3}}),
            Mock(**{"fetchone.return_value": {"n": 49}}),
        ) as db:
            self.assertEqual(instructor_service.issue_auth_codes(self.teacher, 4, 2).code, "invalid_input")
            self.assertEqual(db.execute.call_count, 3)

    def test_a_colliding_generated_code_is_retried(self):
        with self.database(
            Mock(**{"fetchone.return_value": (1,)}),
            Mock(**{"fetchone.return_value": {"instructor_id": 3}}),
            Mock(**{"fetchone.return_value": {"n": 0}}),
            Mock(**{"fetchone.return_value": None}),
            Mock(**{"fetchone.return_value": {"code": "BBBBBBBB"}}),
        ) as db, patch.object(instructor_service.secrets, "choice", side_effect="AAAAAAAABBBBBBBB"):
            self.assertEqual(instructor_service.issue_auth_codes(self.teacher, 4, 1).data, ["BBBBBBBB"])
            self.assertEqual(db.execute.call_args_list[-2].args[1], ("AAAAAAAA", 4, 3))
            self.assertEqual(db.execute.call_args_list[-1].args[1], ("BBBBBBBB", 4, 3))


@contextmanager
def context_for(value):
    yield value
