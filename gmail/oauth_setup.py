"""Authorize a Desktop OAuth client only when explicitly invoked."""

import argparse
import os
import sys
from webbrowser import Error as BrowserError

from google.auth.exceptions import GoogleAuthError
from google_auth_oauthlib.flow import InstalledAppFlow, WSGITimeoutError
from oauthlib.oauth2 import OAuth2Error
from requests import RequestException

from gmail import CREDENTIALS_PATH, GMAIL_SCOPE, TOKEN_PATH


def main() -> int:
    parser = argparse.ArgumentParser(description="Authorize a Gmail sender in a local browser.")
    parser.add_argument("--authorize", action="store_true", required=True)
    parser.parse_args()

    if TOKEN_PATH.exists() or TOKEN_PATH.is_symlink():
        print("A Gmail token already exists. Move it to a private location before reauthorizing.", file=sys.stderr)
        return 1
    if not CREDENTIALS_PATH.is_file():
        print("Place the Desktop OAuth client JSON at the documented credentials path.", file=sys.stderr)
        return 1

    try:
        flow = InstalledAppFlow.from_client_secrets_file(
            str(CREDENTIALS_PATH), scopes=[GMAIL_SCOPE], autogenerate_code_verifier=True
        )
        if flow.client_type != "installed":
            print("A Desktop OAuth client is required.", file=sys.stderr)
            return 1
        credentials = flow.run_local_server(
            host="localhost", port=0, timeout_seconds=180,
            authorization_prompt_message="", include_granted_scopes="false",
        )
        granted = credentials.granted_scopes or credentials.scopes
        if set(granted or ()) != {GMAIL_SCOPE} or not credentials.refresh_token:
            print("Google did not grant a refreshable Gmail send-only authorization.", file=sys.stderr)
            return 1
        token = credentials.to_json()
        fd = os.open(TOKEN_PATH, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as token_file:
            token_file.write(token)
    except (OSError, ValueError, GoogleAuthError, OAuth2Error, RequestException, WSGITimeoutError, BrowserError):
        print("Gmail authorization failed. Check the Desktop client and consent configuration.", file=sys.stderr)
        return 1

    print("Gmail send-only authorization saved.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
