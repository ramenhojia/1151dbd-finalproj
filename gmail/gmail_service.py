"""Send enrollment notifications with an already authorized Gmail account."""

import argparse
import base64
import json
from email.errors import HeaderParseError
from email.headerregistry import Address
from email.message import EmailMessage
from email.policy import SMTP
from typing import TypedDict

from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import Error, HttpError
from httplib2 import HttpLib2Error

from gmail import GMAIL_SCOPE, TOKEN_PATH


class NotificationResult(TypedDict):
    ok: bool
    code: str
    message: str
    data: dict[str, str] | None


def _failure(code: str, message: str) -> NotificationResult:
    return {"ok": False, "code": code, "message": message, "data": None}


class GmailNotificationService:
    def send_email(self, recipient: str, subject: str, body: str) -> NotificationResult:
        if not isinstance(recipient, str) or not recipient.strip() or "\r" in recipient or "\n" in recipient:
            return _failure("invalid_recipient", "Provide a single valid email address.")
        try:
            address = Address(addr_spec=recipient.strip())
            if not address.username or not address.domain:
                raise ValueError("Address needs a local part and domain")
        except (ValueError, HeaderParseError, IndexError):
            return _failure("invalid_recipient", "Provide a single valid email address.")

        if not isinstance(subject, str) or not isinstance(body, str):
            return _failure("invalid_message", "Provide a valid email subject and body.")
        try:
            message = EmailMessage(policy=SMTP)
            message["To"] = address
            message["Subject"] = subject
            message.set_content(body)
            raw = base64.urlsafe_b64encode(message.as_bytes()).decode("ascii")
        except (TypeError, ValueError):
            return _failure("invalid_message", "Provide a valid email subject and body.")

        try:
            info = json.loads(TOKEN_PATH.read_text(encoding="utf-8"))
            if not isinstance(info, dict) or info.get("scopes") != [GMAIL_SCOPE]:
                return _failure("invalid_token", "A Gmail send-only token is required. Run the authorization CLI.")
            for key in ("refresh_token", "client_id", "client_secret"):
                if not isinstance(info.get(key), str) or not info[key]:
                    return _failure("invalid_token", "The Gmail token is incomplete. Reauthorize Gmail.")
            for key in ("token", "expiry"):
                if info.get(key) is not None and not isinstance(info[key], str):
                    return _failure("invalid_token", "The Gmail token has invalid fields. Reauthorize Gmail.")
            credentials = Credentials.from_authorized_user_info(info, scopes=[GMAIL_SCOPE])
        except FileNotFoundError:
            return _failure("missing_credentials", "Gmail authorization is missing. Run the authorization CLI.")
        except (OSError, ValueError, TypeError):
            return _failure("invalid_token", "The Gmail token could not be loaded. Check the private token file.")

        try:
            if not credentials.valid:
                if not credentials.refresh_token:
                    return _failure("invalid_token", "The Gmail token cannot be refreshed. Reauthorize Gmail.")
                credentials.refresh(Request())
                if not credentials.valid:
                    return _failure("invalid_token", "The refreshed Gmail token is invalid. Reauthorize Gmail.")
            if credentials.granted_scopes and set(credentials.granted_scopes) != {GMAIL_SCOPE}:
                return _failure("invalid_token", "Google did not grant send-only access. Reauthorize Gmail.")
            with build("gmail", "v1", credentials=credentials, static_discovery=True, cache_discovery=False) as gmail:
                response = gmail.users().messages().send(userId="me", body={"raw": raw}).execute()
        except GoogleAuthError:
            return _failure("authorization_error", "Gmail authorization failed. Check the account and authorization.")
        except HttpError as error:
            if error.resp.status in (401, 403):
                return _failure("authorization_error", "Gmail denied the send request. Check account and API access.")
            return _failure("gmail_api_error", "Gmail could not complete the send request.")
        except (Error, HttpLib2Error, OSError, ValueError):
            return _failure("gmail_api_error", "Gmail could not complete the send request.")

        message_id = response.get("id") if isinstance(response, dict) else None
        if not isinstance(message_id, str) or not message_id:
            return _failure("gmail_api_error", "Gmail did not return a message ID.")
        return {"ok": True, "code": "ok", "message": "Email sent.", "data": {"message_id": message_id}}

    def send_enrollment_confirmation(
        self, recipient: str, student_name: str, course_code: str, course_title: str,
        section_number: str, term: str,
    ) -> NotificationResult:
        return self.send_email(
            recipient,
            f"Enrollment confirmed: {course_code}",
            f"Hello {student_name},\n\n"
            f"Your enrollment in {course_code} — {course_title}, "
            f"section {section_number}, for {term} is confirmed.\n",
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="Send one explicitly requested Gmail test email.")
    commands = parser.add_subparsers(dest="command", required=True)
    send_test = commands.add_parser("send-test")
    send_test.add_argument("--recipient", required=True)
    args = parser.parse_args()
    result = GmailNotificationService().send_email(
        args.recipient, "University registration Gmail test", "This is a test notification."
    )
    print(json.dumps(result))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
