from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from app.access import router as access_router
from app.auth import router as auth_router
from app.challenges import router as challenges_router

app = FastAPI(title="Campus Lab Access")
app.include_router(auth_router)
app.include_router(challenges_router)
app.include_router(access_router)


@app.exception_handler(SQLAlchemyError)
def database_unavailable(request: Request, exc: SQLAlchemyError) -> JSONResponse:
    # fail closed: a database error never lets a request through
    return JSONResponse(status_code=503, content={"detail": "database unavailable"})


@app.get("/health")
def health():
    # confirms only that the app is running
    return {"status": "ok"}
