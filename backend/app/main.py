import getpass
import sys
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from app.access import router as access_router
from app.audit import RecorderKeyError, unlock_recorder
from app.audit_admin import router as audit_admin_router
from app.auth import router as auth_router
from app.challenges import router as challenges_router
from app.credential_status import router as credential_status_router
from app.door_status import router as door_status_router
from app.config import get_settings
from app.private_files import FileProtectionError, access_principals, current_windows_user


def read_recorder_password() -> str:
    # getpass on windows needs a real console, without one it would wait unseen for ever
    if not sys.stdin.isatty():
        raise SystemExit("the recorder password prompt needs an interactive terminal (PowerShell or cmd), backend not started")
    return getpass.getpass("Recorder key password: ")


def load_recorder_key():
    """ask once for the recorder password, keep the unlocked key in memory only."""
    path = get_settings().recorder_keystore
    if not path.exists():
        print("No recorder key found, every door attempt will be denied until one is created.")
        return None
    if sys.platform == "win32":
        try:
            me, _ = current_windows_user()
            readable_by = access_principals(path)
        except FileProtectionError:
            readable_by = None
        if readable_by != {me}:
            raise SystemExit("the recorder key is readable by other accounts, backend not started")
    try:
        account = unlock_recorder(path, read_recorder_password())
    except RecorderKeyError as error:
        # a wrong password stops startup instead of running without audits
        raise SystemExit(f"{error}, backend not started") from None
    # the address is public, so it can be compared with the one register-recorder used
    print(f"Recorder key unlocked for {account.address}. Run a single worker process.")
    return account


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.recorder_account = load_recorder_key()
    yield
    app.state.recorder_account = None


app = FastAPI(title="Campus Lab Access", lifespan=lifespan)
app.include_router(auth_router)
app.include_router(challenges_router)
app.include_router(access_router)
app.include_router(audit_admin_router)
app.include_router(credential_status_router)
app.include_router(door_status_router)


@app.exception_handler(SQLAlchemyError)
def database_unavailable(request: Request, exc: SQLAlchemyError) -> JSONResponse:
    # fail closed: a database error never lets a request through
    return JSONResponse(status_code=503, content={"detail": "database unavailable"})


@app.get("/health")
def health():
    # confirms only that the app is running
    return {"status": "ok"}
