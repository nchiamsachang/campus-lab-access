import re
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from app.challenges import consume_challenge, create_challenge
from app.models import Challenge

NONCE_PATTERN = re.compile(r"^0x[0-9a-f]{64}$")


def add_expired_challenge(db_session, nonce="0x" + "e" * 64, lab_id="lab-101"):
    db_session.execute(
        text(
            "INSERT INTO challenges (nonce, lab_id, created_at, expires_at) "
            "VALUES (:nonce, :lab_id, now() - interval '40 seconds', now() - interval '10 seconds')"
        ),
        {"nonce": nonce, "lab_id": lab_id},
    )
    return nonce


def test_issue_challenge(client, db_session):
    r = client.post("/challenges", json={"lab_id": "lab-101"})
    assert r.status_code == 201
    body = r.json()
    assert body["lab_id"] == "lab-101"
    assert NONCE_PATTERN.match(body["nonce"])
    lifetime = db_session.scalar(
        select(Challenge.expires_at - Challenge.created_at).where(Challenge.nonce == body["nonce"])
    )
    assert lifetime.total_seconds() == 30


def test_each_challenge_gets_a_new_nonce(client):
    nonces = {client.post("/challenges", json={"lab_id": "lab-101"}).json()["nonce"] for _ in range(5)}
    assert len(nonces) == 5


@pytest.mark.parametrize("lab_id", ["", "Lab-101", "lab 101", "-lab", "x" * 33, "lab;drop"])
def test_issue_challenge_rejects_bad_lab_id(client, lab_id):
    assert client.post("/challenges", json={"lab_id": lab_id}).status_code == 422


def test_consume_fresh_challenge(db_session):
    challenge = create_challenge(db_session, "lab-101")
    result = consume_challenge(db_session, challenge.nonce, "lab-101")
    assert result.ok
    assert result.challenge_id == challenge.id
    used_at = db_session.scalar(select(Challenge.used_at).where(Challenge.id == challenge.id))
    assert used_at is not None


def test_consume_rejects_reuse(db_session):
    challenge = create_challenge(db_session, "lab-101")
    assert consume_challenge(db_session, challenge.nonce, "lab-101").ok
    result = consume_challenge(db_session, challenge.nonce, "lab-101")
    assert not result.ok
    assert result.reason == "challenge already used"


def test_consume_rejects_expired_challenge(db_session):
    nonce = add_expired_challenge(db_session)
    result = consume_challenge(db_session, nonce, "lab-101")
    assert not result.ok
    assert result.reason == "challenge expired"
    used_at = db_session.scalar(select(Challenge.used_at).where(Challenge.nonce == nonce))
    assert used_at is None


def test_consume_rejects_unknown_nonce(db_session):
    result = consume_challenge(db_session, "0x" + "a" * 64, "lab-101")
    assert not result.ok
    assert result.reason == "unknown challenge"
    assert result.challenge_id is None


def test_consume_rejects_other_lab(db_session):
    challenge = create_challenge(db_session, "lab-101")
    result = consume_challenge(db_session, challenge.nonce, "lab-202")
    assert not result.ok
    assert result.reason == "challenge is for another lab"
    # the right lab can still use it afterwards
    assert consume_challenge(db_session, challenge.nonce, "lab-101").ok


def test_issue_challenge_fails_closed_when_database_is_down(broken_db_client):
    r = broken_db_client.post("/challenges", json={"lab_id": "lab-101"})
    assert r.status_code == 503


def test_simultaneous_use_lets_only_one_through(engine):
    # real commits on separate connections, so this test cleans up after itself
    with Session(engine) as setup:
        nonce = create_challenge(setup, "lab-101").nonce

    attempts = 8
    barrier = threading.Barrier(attempts)

    def try_consume(_):
        with Session(engine) as session:
            barrier.wait()
            result = consume_challenge(session, nonce, "lab-101")
            session.commit()
            return result

    try:
        with ThreadPoolExecutor(max_workers=attempts) as pool:
            results = list(pool.map(try_consume, range(attempts)))
        assert sum(r.ok for r in results) == 1
        assert {r.reason for r in results if not r.ok} == {"challenge already used"}
    finally:
        with Session(engine) as cleanup:
            cleanup.execute(delete(Challenge).where(Challenge.nonce == nonce))
            cleanup.commit()
