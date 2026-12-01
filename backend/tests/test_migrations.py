import pytest
from alembic import command
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError

TABLES = {"staff_accounts", "staff_sessions", "challenges", "access_attempts"}
WALLET = "0x" + "ab" * 20


def insert(conn, statement: str, **params) -> None:
    conn.execute(text(statement), params)


def test_upgrade_creates_tables(engine):
    assert TABLES <= set(inspect(engine).get_table_names())


def test_downgrade_and_upgrade_can_repeat(engine, alembic_config):
    command.downgrade(alembic_config, "base")
    assert not TABLES & set(inspect(engine).get_table_names())
    command.upgrade(alembic_config, "head")
    assert TABLES <= set(inspect(engine).get_table_names())


STAFF_SQL = (
    "INSERT INTO staff_accounts (username, password_hash, role, issuer_type) "
    "VALUES (:username, 'hash', :role, :issuer_type)"
)


def test_staff_accepts_admin_and_issuer(conn):
    insert(conn, STAFF_SQL, username="admin1", role="admin", issuer_type=None)
    insert(conn, STAFF_SQL, username="safety1", role="issuer", issuer_type="safety_training")
    count = conn.execute(text("SELECT count(*) FROM staff_accounts")).scalar_one()
    assert count == 2


@pytest.mark.parametrize(
    "username, role, issuer_type",
    [
        ("issuer1", "issuer", None),
        ("admin1", "admin", "enrollment"),
        ("student1", "student", None),
        ("issuer2", "issuer", "parking"),
        ("Admin1", "admin", None),
    ],
    ids=[
        "issuer-without-type",
        "admin-with-type",
        "unknown-role",
        "unknown-issuer-type",
        "uppercase-username",
    ],
)
def test_staff_rejects_invalid_rows(conn, username, role, issuer_type):
    with pytest.raises(IntegrityError):
        insert(conn, STAFF_SQL, username=username, role=role, issuer_type=issuer_type)


def test_staff_rejects_duplicate_username(conn):
    insert(conn, STAFF_SQL, username="admin1", role="admin", issuer_type=None)
    with pytest.raises(IntegrityError):
        insert(conn, STAFF_SQL, username="admin1", role="admin", issuer_type=None)


CHALLENGE_SQL = (
    "INSERT INTO challenges (nonce, lab_id, expires_at) "
    "VALUES (:nonce, 'lab-101', now() + CAST(:ttl AS interval))"
)


def test_challenge_accepts_thirty_second_lifetime(conn):
    insert(conn, CHALLENGE_SQL, nonce="n1", ttl="30 seconds")


@pytest.mark.parametrize("ttl", ["31 seconds", "0 seconds", "-5 seconds"])
def test_challenge_rejects_bad_lifetime(conn, ttl):
    with pytest.raises(IntegrityError):
        insert(conn, CHALLENGE_SQL, nonce="n1", ttl=ttl)


def test_challenge_rejects_duplicate_nonce(conn):
    insert(conn, CHALLENGE_SQL, nonce="n1", ttl="30 seconds")
    with pytest.raises(IntegrityError):
        insert(conn, CHALLENGE_SQL, nonce="n1", ttl="30 seconds")


def test_challenge_rejects_use_after_expiry(conn):
    insert(conn, CHALLENGE_SQL, nonce="n1", ttl="30 seconds")
    with pytest.raises(IntegrityError):
        conn.execute(
            text("UPDATE challenges SET used_at = expires_at + interval '1 second'")
        )


ATTEMPT_SQL = (
    "INSERT INTO access_attempts (lab_id, wallet_address, decision, reason, audit_hash, audit_status) "
    "VALUES ('lab-101', :wallet, :decision, 'test', :audit_hash, 'failed')"
)


def test_attempt_accepts_valid_row(conn):
    insert(conn, ATTEMPT_SQL, wallet=WALLET, decision="deny", audit_hash="0x" + "0" * 64)


@pytest.mark.parametrize(
    "wallet, decision, audit_hash",
    [
        (WALLET, "maybe", None),
        ("0x123", "deny", None),
        (WALLET, "allow", "not-a-hash"),
    ],
    ids=["unknown-decision", "bad-wallet-address", "bad-audit-hash"],
)
def test_attempt_rejects_invalid_rows(conn, wallet, decision, audit_hash):
    with pytest.raises(IntegrityError):
        insert(conn, ATTEMPT_SQL, wallet=wallet, decision=decision, audit_hash=audit_hash)


def test_attempt_needs_a_salt_unless_its_audit_failed(conn):
    with pytest.raises(IntegrityError):
        conn.execute(text(
            "INSERT INTO access_attempts (lab_id, decision, reason, audit_status) VALUES ('lab-101', 'deny', 'test', 'pending')"
        ))
