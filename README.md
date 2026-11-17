# Campus Lab Access

A capstone project for controlling access to a simulated campus lab using signed digital credentials and blockchain records.

Students need valid enrollment, safety training, and lab permission credentials from three separate authorities. They sign a one-time QR challenge with their wallet, and the backend checks their credentials and allowed lab hours before granting access.

## Status

- FastAPI app in `backend/` with `GET /health`, which only confirms the app is running.
- PostgreSQL tables for staff accounts, login sessions, door challenges and access attempts, created with Alembic migrations.
- Staff login for admins and issuers: `POST /auth/login`, `POST /auth/logout`, `GET /auth/me`, and the admin-only `GET /admin/staff`. Passwords are stored as argon2 hashes and the session cookie is HttpOnly.
- Door challenges: `POST /challenges` gives a door station a one-time random nonce for its lab. It expires after 30 seconds and can be used once, even when several requests arrive at the same moment.
- Tests for the health check, the table rules, challenges (expiry, reuse, wrong lab, simultaneous use), and login (right and wrong password, unknown user, expired session, logout, admin-only access, database down).

No credentials, door checks or blockchain code yet.

## Run the backend

Needs Windows, Python 3.13 and PostgreSQL 17 (`winget install --id PostgreSQL.PostgreSQL.17 --interactive`). From `backend/`:

```powershell
py -3.13 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe scripts\create_db.py
.venv\Scripts\python.exe -m alembic upgrade head
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

`create_db.py` asks for your PostgreSQL `postgres` password, creates a `campus_lab` user with the `campus_lab` and `campus_lab_test` databases, and writes the connection settings to `backend/.env` (never committed). Then open `http://127.0.0.1:8000/health`, which returns `{"status": "ok"}`. Stop the server with Ctrl+C.

To add a staff account (asks for a password of at least 12 characters):

```powershell
.venv\Scripts\python.exe scripts\create_staff.py admin_ada --role admin
.venv\Scripts\python.exe scripts\create_staff.py safety_sam --role issuer --issuer-type safety_training
```

## Planned stack

- Frontend: React
- Backend: Python / FastAPI
- Database: PostgreSQL
- Blockchain: Solidity / Hardhat, with web3.py
- Credential signing: EIP-712

## Team

- Blake Matyja: Frontend
- Nathan Chiamsachang: Backend
- Leo Castro-Morales: Research and documentation

## First demo

Issue three credentials to a test student, allow entry, revoke one credential, and deny the next attempt. Store access details in PostgreSQL and record audit hashes on the local blockchain.

Use test users and a simulated door. Hardware and campus-system integrations come later.

## Security goals

- Check signatures, issuer permissions, credential ownership, expiry, revocation, and lab hours on the backend.
- Make challenges expire after 30 seconds and prevent reuse, including simultaneous requests.
- Restrict administrative actions and deny entry if required checks fail or cannot complete.
- Keep private keys out of source control and logs, and personal details off-chain.
- Use established cryptographic libraries and test forgery, replay, unauthorized access, and log tampering.

Security checks are planned, not yet verified. The local blockchain is a development simulation.

## Next step

Roadmap step 6: a Hardhat project with contracts for the issuer registry, revocations, lab policy and audit hashes.
