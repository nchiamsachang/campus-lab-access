"""Create the project database user and databases on a local PostgreSQL.

Run from backend/ with the venv interpreter. Safe to run again.
"""

import argparse
import getpass
import secrets
import sys
from pathlib import Path

import psycopg
from psycopg import sql
from sqlalchemy.engine import make_url

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from app.config import ENV_FILE, get_settings  # noqa: E402

APP_USER = "campus_lab"
APP_DB = "campus_lab"
TEST_DB = "campus_lab_test"


def write_env_file(host: str, port: int) -> None:
    # generate a random password once and keep it only in backend/.env
    password = secrets.token_urlsafe(24)
    base = f"postgresql+psycopg://{APP_USER}:{password}@{host}:{port}"
    ENV_FILE.write_text(
        f"DATABASE_URL={base}/{APP_DB}\nTEST_DATABASE_URL={base}/{TEST_DB}\n",
        encoding="utf-8",
    )
    print(f"wrote {ENV_FILE.name} with a new generated password")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5432)
    parser.add_argument("--admin-user", default="postgres")
    args = parser.parse_args()

    if not ENV_FILE.exists():
        write_env_file(args.host, args.port)
    settings = get_settings()
    if not settings.database_url or not settings.test_database_url:
        print("DATABASE_URL and TEST_DATABASE_URL must both be set in .env")
        return 1

    app_url = make_url(settings.database_url)
    test_url = make_url(settings.test_database_url)
    admin_password = getpass.getpass(f"password for PostgreSQL user {args.admin_user}: ")

    with psycopg.connect(
        host=args.host,
        port=args.port,
        user=args.admin_user,
        password=admin_password,
        dbname="postgres",
        autocommit=True,
    ) as conn:
        role = sql.Identifier(app_url.username)
        exists = conn.execute(
            "SELECT 1 FROM pg_roles WHERE rolname = %s", (app_url.username,)
        ).fetchone()
        # keep the role password in sync with .env on every run
        verb = "ALTER" if exists else "CREATE"
        conn.execute(
            sql.SQL(verb + " ROLE {} LOGIN PASSWORD {}").format(
                role, sql.Literal(app_url.password)
            )
        )
        print(f"{verb.lower()}d role {app_url.username}")

        for name in (app_url.database, test_url.database):
            found = conn.execute(
                "SELECT 1 FROM pg_database WHERE datname = %s", (name,)
            ).fetchone()
            if found:
                print(f"database {name} already exists")
                continue
            conn.execute(
                sql.SQL("CREATE DATABASE {} OWNER {}").format(sql.Identifier(name), role)
            )
            print(f"created database {name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
