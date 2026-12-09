"""Gmail configuration shared by the authorization CLI and notification service."""

from pathlib import Path


GMAIL_SCOPE = "https://www.googleapis.com/auth/gmail.send"
CONFIG_DIR = Path.home() / ".config" / "university_registration" / "gmail"
CREDENTIALS_PATH = CONFIG_DIR / "credentials.json"
TOKEN_PATH = CONFIG_DIR / "token.json"
