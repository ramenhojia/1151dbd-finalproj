import os
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from psycopg.rows import dict_row


def get_connection():
    load_dotenv(Path(__file__).resolve().parent.parent / ".env", override=False)
    return psycopg.connect(
        os.environ["DATABASE_URL"], row_factory=dict_row, connect_timeout=5
    )


if __name__ == "__main__":
    try:
        with get_connection() as connection:
            connection.execute("SELECT current_database(), current_user;").fetchone()
    except (KeyError, ValueError, psycopg.Error):
        raise SystemExit("Database connection test failed.") from None
    print("Database connection test passed.")
