import base64
import io
import json
import unittest
from contextlib import redirect_stderr
from email import policy
from email.parser import BytesParser
from unittest.mock import patch

from google.auth.exceptions import RefreshError
from googleapiclient.errors import HttpError
from httplib2 import Response

from gmail.gmail_service import GmailNotificationService, main
from gmail import GMAIL_SCOPE


class GmailNotificationServiceTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("Network is forbidden")))
        self.token = self.enterContext(patch("gmail.gmail_service.TOKEN_PATH"))
        self.token.read_text.return_value = json.dumps({
            "scopes": [GMAIL_SCOPE], "refresh_token": "mock", "client_id": "mock", "client_secret": "mock",
        })
        factory = self.enterContext(patch("gmail.gmail_service.Credentials"))
        self.credentials = factory.from_authorized_user_info.return_value
        self.credentials.valid = True
        self.credentials.granted_scopes = None
        self.request = self.enterContext(patch("gmail.gmail_service.Request"))
        self.build = self.enterContext(patch("gmail.gmail_service.build"))
        gmail = self.build.return_value.__enter__.return_value
        self.send = gmail.users.return_value.messages.return_value.send
        self.execute = self.send.return_value.execute
        self.execute.return_value = {"id": "mock-gmail-id"}
        self.service = GmailNotificationService()

    def test_send_encodes_message_and_returns_id(self):
        result = self.service.send_email("student@example.com", "Enrolled", "Hello — good luck!")
        self.assertEqual(result, {
            "ok": True, "code": "ok", "message": "Email sent.", "data": {"message_id": "mock-gmail-id"},
        })
        self.assertEqual(json.loads(json.dumps(result)), result)
        self.send.assert_called_once()
        self.assertEqual(self.send.call_args.kwargs["userId"], "me")
        encoded = self.send.call_args.kwargs["body"]["raw"]
        decoded = BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(encoded))
        self.assertEqual(str(decoded["To"]), "student@example.com")
        self.assertEqual(str(decoded["Subject"]), "Enrolled")
        self.assertEqual(decoded.get_content().strip(), "Hello — good luck!")
        self.execute.assert_called_once_with()

    def test_enrollment_confirmation_contains_course_details(self):
        result = self.service.send_enrollment_confirmation(
            "student@example.com", "Mira Vesper", "CS101", "Introduction to Programming", "01", "2026-Fall"
        )
        self.assertTrue(result["ok"])
        encoded = self.send.call_args.kwargs["body"]["raw"]
        decoded = BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(encoded))
        self.assertEqual(str(decoded["Subject"]), "Enrollment confirmed: CS101")
        self.assertIn("Mira Vesper", decoded.get_content())
        self.assertIn("Introduction to Programming, section 01, for 2026-Fall", decoded.get_content())

    def test_missing_credentials(self):
        self.token.read_text.side_effect = FileNotFoundError
        result = self.service.send_email("student@example.com", "Subject", "Body")
        self.assertEqual(result["code"], "missing_credentials")
        self.build.assert_not_called()

    def test_invalid_token(self):
        for token in ("not JSON", "{}", '{"scopes": ["wrong-scope"]}', json.dumps({"scopes": [GMAIL_SCOPE]})):
            with self.subTest(token=token):
                self.token.read_text.return_value = token
                self.assertEqual(self.service.send_email("student@example.com", "Subject", "Body")["code"], "invalid_token")
        self.build.assert_not_called()

    def test_invalid_recipients_do_not_load_credentials(self):
        for address in ("", "invalid", "a@", "a@example.com, b@example.com", "a@example.com\nBcc: b@example.com"):
            with self.subTest(address=address):
                self.assertEqual(self.service.send_email(address, "Subject", "Body")["code"], "invalid_recipient")
        self.token.read_text.assert_not_called()
        self.build.assert_not_called()

    def test_expired_token_is_refreshed_in_memory(self):
        self.credentials.valid = False
        self.credentials.refresh.side_effect = lambda _: setattr(self.credentials, "valid", True)
        self.assertTrue(self.service.send_email("student@example.com", "Subject", "Body")["ok"])
        self.credentials.refresh.assert_called_once_with(self.request.return_value)

    def test_failed_refresh_is_sanitized(self):
        self.credentials.valid = False
        self.credentials.refresh.side_effect = RefreshError("private refresh details")
        result = self.service.send_email("student@example.com", "Subject", "Body")
        self.assertEqual(result["code"], "authorization_error")
        self.assertNotIn("private refresh details", json.dumps(result))
        self.build.assert_not_called()

    def test_api_errors_are_sanitized(self):
        for status, code in ((401, "authorization_error"), (403, "authorization_error"), (500, "gmail_api_error")):
            with self.subTest(status=status):
                self.execute.side_effect = HttpError(
                    Response({"status": str(status)}), b'{"error":{"message":"private server details"}}'
                )
                result = self.service.send_email("student@example.com", "Subject", "Body")
                self.assertFalse(result["ok"])
                self.assertEqual(result["code"], code)
                self.assertNotIn("private server details", json.dumps(result))

    def test_missing_message_id_is_an_api_error(self):
        self.execute.return_value = {}
        self.assertEqual(self.service.send_email("student@example.com", "Subject", "Body")["code"], "gmail_api_error")

    def test_live_cli_requires_the_send_command_and_recipient(self):
        with patch.object(GmailNotificationService, "send_email") as send:
            for args in (["gmail_service"], ["gmail_service", "send-test"]):
                with self.subTest(args=args), patch("sys.argv", args), redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit) as error:
                        main()
                    self.assertEqual(error.exception.code, 2)
            send.assert_not_called()
