# Campus Lab Access

A capstone project for controlling access to a simulated campus lab using signed digital credentials and blockchain records.

Students need valid enrollment, safety training, and lab permission credentials from three separate authorities. They sign a one-time QR challenge with their wallet, and the backend checks their credentials and allowed lab hours before granting access.

## Status

- FastAPI app in `backend/` with `GET /health`, which only confirms the app is running.
- PostgreSQL tables for staff accounts, door challenges and access attempts, created with Alembic migrations.
- Tests for the health check and for the table rules (allowed values, 30-second challenge lifetime, unique usernames and nonces).

No login, credentials, door checks or blockchain code yet.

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

Roadmap step 4: staff login. Admins and issuers sign in with a username and password; wallet signatures are only for opening doors.
