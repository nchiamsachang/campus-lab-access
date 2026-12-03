"""read-only status for the door demo: the lab clock, the submitted credentials' states and today's hours.

it never creates challenges, attempts or transactions, and it never looks anything up by student:
it only answers about the credentials the page sends. POST /access/check stays the only authority.
"""

import json
import re
import threading
import time
from collections import deque
from collections.abc import Callable
from datetime import datetime

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from app.access import chain_opener, utc_now
from app.chain import ChainUnavailable, ChainView
from app.challenges import LAB_ID_PATTERN
from app.credential_status import LABELS, evaluate
from app.hours import LAB_TIMEZONE, lab_local_time, lab_weekday_minute

router = APIRouter()

LAB_ID = re.compile(LAB_ID_PATTERN)
# three credentials fit easily in this
MAX_BODY_BYTES = 64 * 1024
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


class RateLimiter:
    """at most limit requests per window seconds for each client, kept in memory for one worker."""

    def __init__(self, limit: int, window: float):
        self.limit = limit
        self.window = window
        self._hits: dict[str, deque] = {}
        self._lock = threading.Lock()

    def allow(self, client: str) -> bool:
        now = time.monotonic()
        with self._lock:
            # drop clients with no recent requests, so the table cannot grow without bound
            if len(self._hits) > 256:
                self._hits = {k: v for k, v in self._hits.items() if v and v[-1] > now - self.window}
            hits = self._hits.setdefault(client, deque())
            while hits and hits[0] <= now - self.window:
                hits.popleft()
            if len(hits) >= self.limit:
                return False
            hits.append(now)
            return True


# a poll every 3 seconds plus a check after each import stays well inside this
door_limiter = RateLimiter(limit=20, window=10.0)


def get_limiter() -> RateLimiter:
    return door_limiter


def _clock(now: datetime) -> dict:
    local = lab_local_time(now)
    return {"now": local.isoformat(timespec="seconds"), "timezone": str(LAB_TIMEZONE), "weekday": WEEKDAYS[local.weekday()]}


def _hhmm(minute: int) -> str:
    return f"{minute // 60:02d}:{minute % 60:02d}"


def _parse(raw: bytes) -> tuple[str, list[dict]] | str:
    """the lab and up to three credentials, or the reason the request is refused."""
    try:
        data = json.loads(raw)
    except ValueError:
        return "malformed request"
    if not isinstance(data, dict):
        return "malformed request"
    lab_id = data.get("lab_id")
    if not isinstance(lab_id, str) or not LAB_ID.fullmatch(lab_id):
        return "missing or invalid lab id"
    documents = data.get("credentials", [])
    if not isinstance(documents, list) or len(documents) > 3 or not all(isinstance(d, dict) for d in documents):
        return "send at most three credentials"
    kinds = [d.get("primaryType") for d in documents if d.get("primaryType") in LABELS]
    if len(kinds) != len(set(kinds)):
        return "at most one credential of each type"
    return lab_id, documents


def build_status(lab_id: str, documents: list[dict], now: datetime, open_chain: Callable[[], ChainView]) -> JSONResponse:
    clock = _clock(now)
    try:
        view = open_chain()
        credentials = []
        permission = None
        for document in documents:
            result = evaluate(view, document, now)
            # only what the indicators need, nothing about the issuer or the student
            credentials.append({"credential_type": result.get("credential_type"), "status": result["status"]})
            if result["status"] != "invalid" and document["primaryType"] == "LabPermissionCredential":
                message = document["message"]
                permission = {"lab_id": message["labId"], "role": message["accessRole"], "matches_lab": message["labId"] == lab_id}

        hours = {"status": "no permission", "schedule": None}
        if permission is not None:
            # the same contract rule the door uses, for the selected lab and the credential's role
            weekday, minute = lab_weekday_minute(now)
            schedule = view.schedule(lab_id, permission["role"])
            within = view.is_within_hours(lab_id, permission["role"], weekday, minute)
            if not schedule.active:
                hours = {"status": "no schedule", "schedule": None}
            else:
                hours = {
                    "status": "within" if within else "outside",
                    "schedule": {
                        "days": [day for bit, day in enumerate(WEEKDAYS) if schedule.days_mask & (1 << bit)],
                        "open": _hhmm(schedule.open_minute),
                        "close": _hhmm(schedule.close_minute),
                        "open_today": bool(schedule.days_mask & (1 << weekday)),
                    },
                }
        view.confirm_unchanged()
    except ChainUnavailable:
        # no answer from the chain never leaves an old valid or within-hours state standing
        return JSONResponse(status_code=503, content={"detail": "chain unavailable", **clock})
    return JSONResponse(content={
        **clock,
        "lab_id": lab_id,
        "as_of_block": view.block,
        "credentials": credentials,
        "permission": permission,
        "hours": hours,
    })


@router.post("/door/status")
async def door_status(
    request: Request,
    now: datetime = Depends(utc_now),
    open_chain: Callable[[], ChainView] = Depends(chain_opener),
    limiter: RateLimiter = Depends(get_limiter),
):
    client = request.client.host if request.client else "unknown"
    if not limiter.allow(client):
        return JSONResponse(status_code=429, content={"detail": "too many status requests, slow down"})
    declared = request.headers.get("content-length")
    if declared is not None and (not declared.isdigit() or int(declared) > MAX_BODY_BYTES):
        return JSONResponse(status_code=413, content={"detail": "request too large"})
    raw = await request.body()
    if len(raw) > MAX_BODY_BYTES:
        return JSONResponse(status_code=413, content={"detail": "request too large"})
    parsed = _parse(raw)
    if isinstance(parsed, str):
        return JSONResponse(status_code=422, content={"detail": parsed})
    lab_id, documents = parsed
    return await run_in_threadpool(build_status, lab_id, documents, now, open_chain)
