# Campus Lab Access

A capstone project for controlling access to a simulated campus lab using signed digital credentials and blockchain records.

Students need valid enrollment, safety training, and lab permission credentials from three separate authorities. The demo runs on one laptop: pick a fictional student, press "Simulate BearCard Tap", and the student's simulated wallet signs a one-time challenge. The backend checks the credentials, lab hours and on-chain revocations before the simulated door shows Unlocked or Access denied.

## Status

- FastAPI app in `backend/` with `GET /health`, which only confirms the app is running.
- PostgreSQL tables for staff accounts, login sessions, door challenges and access attempts, created with Alembic migrations.
- Staff login for admins and issuers: `POST /auth/login`, `POST /auth/logout`, `GET /auth/me`, and the admin-only `GET /admin/staff`. Passwords are stored as argon2 hashes and the session cookie is HttpOnly.
- Door challenges: `POST /challenges` gives a door station a one-time random nonce for its lab. It expires after 30 seconds and can be used once, even when several requests arrive at the same moment.
- Smart contract `CampusLabAccess` in `contracts/` (Hardhat, local chain only): issuer and admin changes need two different admins, all three credential types are always required, each issuer can revoke only its own credentials, lab hours are set per role in Chicago time, and only the recorder account can append audit hashes. The contract checks a weekday and minute it is given; it does not read the time itself.
- Tests for the health check, the table rules, challenges (expiry, reuse, wrong lab, simultaneous use), and login (right and wrong password, unknown user, expired session, logout, admin-only access, database down).

No credentials, door checks or screens yet, and the backend does not talk to the chain yet.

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

## Run the contracts

Needs Node.js 26 LTS (`winget install --id OpenJS.NodeJS.LTS --exact --version 26.13.1`). From `contracts/`:

```powershell
npm install
npm run typecheck
npx hardhat test
npm run node
```

With the node running, `npm run deploy:local` in a second terminal deploys the contract and sets demo hours for `lab-101`. The local chain forgets everything when the node stops. Until steps 7 and 8, the issuer and recorder are Hardhat's public test accounts.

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

## Demo plan

Grant entry with valid credentials, revoke the safety training credential on the local blockchain, wait for confirmation, then deny the next simulated tap. An activity log shows each attempt and whether its audit hash is confirmed on-chain.

Fictional students only. No card reader, phone, physical lock or UCA system is needed. A real BearCard tap is future work.

## Security goals

- Check signatures, issuer permissions, credential ownership, expiry, revocation, and lab hours on the backend.
- Make challenges expire after 30 seconds and prevent reuse, including simultaneous requests.
- Restrict administrative actions and deny entry if required checks fail or cannot complete.
- Keep private keys out of source control and logs, and personal details off-chain.
- Use established cryptographic libraries and test forgery, replay, unauthorized access, and log tampering.

The BearCard tap is simulated. Choosing a test ID does not prove a real card tap or wallet ownership, so entry still requires the wallet's signature over a fresh challenge. In the demo that wallet runs in the browser with fictional keys held only in memory, so reloading it means issuing credentials again. Issuers sign with a separate local tool and their own keys. One laptop demonstrates signature checks and separate issuer roles, not separate devices or organizations.

Credential, revocation and access checks are planned, not yet verified. The local blockchain is a development simulation.

## Next step

Roadmap step 7: credential issuance with the local issuer tool and its encrypted issuer keys.
