# Campus Lab Access

A capstone project for controlling access to a simulated campus lab using signed digital credentials and blockchain records.

Students need valid enrollment, safety training, and lab permission credentials from three separate authorities. The demo runs on one laptop: pick a fictional student, press "Simulate BearCard Tap", and the student's simulated wallet signs a one-time challenge. The backend checks the credentials, lab hours and on-chain revocations before the simulated door shows Unlocked or Access denied.

## Status

- FastAPI app in `backend/` with `GET /health`, which only confirms the app is running.
- PostgreSQL tables for staff accounts, login sessions, door challenges and access attempts, created with Alembic migrations.
- Staff login for admins and issuers: `POST /auth/login`, `POST /auth/logout`, `GET /auth/me`, and the admin-only `GET /admin/staff`. Passwords are stored as argon2 hashes and the session cookie is HttpOnly.
- Door challenges: `POST /challenges` gives a door station a one-time random nonce for its lab. It expires after 30 seconds and can be used once, even when several requests arrive at the same moment.
- Smart contract `CampusLabAccess` in `contracts/` (Hardhat, local chain only): issuer and admin changes need two different admins, all three credential types are always required, each issuer can revoke only its own credentials, lab hours are set per role in Chicago time, only the recorder account can append audit hashes, and each deployment gets a fresh random public salt. The contract checks a weekday and minute it is given; it does not read the time itself.
- Issuer tool in `issuer-tool/`: one encrypted key per issuer (department, safety office, faculty sponsor) and signed EIP-712 credentials for enrollment, safety training and lab permission, saved as local JSON files. It signs only after the chain confirms the issuer is active for that credential type.
- Door access check: `POST /access/check` takes the lab, fictional test ID, wallet, the wallet's signature over a fresh challenge and the three credentials. It checks every credential against the contract (issuer, revocation, deployment salt), the lab and the role's hours in Chicago time, logs every attempt to PostgreSQL, and denies on any error. A test ID alone never opens the door. Every attempt's hash is written on chain by the backend's recorder key, and the door opens only once that audit is confirmed. Admins can check one attempt with `GET /admin/audit/{id}` or all of them with `GET /admin/audit`, which also finds deleted rows. The hash covers the attempt's id, time, lab, test ID, wallet, verification flag, challenge, check decision, reason and salt; the audit status and the backend's saved final result (door_result) are stored beside it and are not covered by the hash, so the saved result is not independently tamper-evident; the check only flags it when it contradicts the hashed fields. The reported `door_opened` is the simulated authorization outcome taken from that saved result (unknown if none was saved), not proof that a physical door moved.
- Tests for the health check, the table rules, challenges (expiry, reuse, wrong lab, simultaneous use), and login (right and wrong password, unknown user, expired session, logout, admin-only access, database down).
- Demo screens in `frontend/` (React, TypeScript): pick a fictional student, import their credentials into an in-memory wallet, press "Simulate BearCard Tap", and the door shows Unlocked or Access denied with the reason and audit status. A separate staff portal (step 10b, switch at the top of the page) has staff sign-in and sign-out, an activity log showing each attempt's audit status and door outcome (Unknown, Unverified and Inconsistent results are shown as such), and an admin-only audit check: each history row shows its attempt ID and Chicago time, and admins press Check audit on a row to see its recomputed, stored and on-chain hashes. The door screen shows each imported credential's live status (valid, revoked once confirmed on chain, expired, not yet valid, issuer not active, invalid, or status unavailable), checked every 3 seconds through the read-only `POST /door/status`, plus the backend's Chicago time and today's on-chain hours for the selected lab and role. The tap result stays the decision. Switching views keeps the staff session and the student wallets; only Sign out ends the session. The live check covers the portal's sign-in, history, audit check and sign-out against the real backend and chain; the screens have not been checked by eye in a real browser yet.

## Run the demo

After the one-time setup in the sections below (venvs, `npm install`, database, `create_recorder_key.py`, `init-keys`), from the repo root in PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\demo\start.ps1
```

It starts the chain, deploys, registers the issuers and recorder, opens the backend in its own window (**type the recorder password there**) and opens the page. In the page, click Copy next to the wallet address, then:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\demo\issue.ps1
```

Paste the address and **enter each issuer's password** when asked; it issues the three credentials for TEST-0001 at the fictional `lab-open-demo` (assistant role, open every day and every minute; the page selects it by default, and `start.ps1` sets its hours with two admin approvals) into a new folder `issuer-tool\credentials\<date>_<time>_TEST-0001\` (enrollment.json, safety-training.json, lab-permission.json) and prints that folder. Click Import credentials in the page and select the three files, then tap. To show a revocation, copy the one-line revoke command it prints (it changes into `issuer-tool` and names that folder's safety-training.json); the indicator turns to Revoked once confirmed, and the next tap is denied. Credentials issued for another lab are refused at `lab-open-demo`, so issue a new set after this change; `-Lab lab-101` still issues for lab-101 (assistant hours Monday to Saturday, 07:00 to 22:00 Chicago time). For an hours denial, `start.ps1` also sets the fictional `lab-closed-demo` to be closed today and tomorrow (two admin approvals, `npm run closed-lab:local` to redo it): run `issue.ps1 -Lab lab-closed-demo`, import that set, pick that lab and tap. When done:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\demo\stop.ps1
```

`stop.ps1` closes only the windows `start.ps1` opened. `start.ps1` refuses to run if a chain, backend or dev server is already running; `-UseRunningChain` deploys a new contract on a running chain instead. `-ExecutionPolicy Bypass` applies to that one command only.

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

With the node running, `npm run deploy:local` in a second terminal deploys the contract and sets demo hours for `lab-101`. The local chain forgets everything when the node stops. The recorder is still one of Hardhat's public test accounts until step 8.

## Issue credentials

One-time setup, from `issuer-tool/` (Python 3.13):

```powershell
py -3.13 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m pytest -q -rs
.venv\Scripts\python.exe -m issuer_tool init-keys
```

`-rs` lists skipped tests: the chain and ethers tests need Node on PATH and `npm install` plus `npm run build` in `contracts/`. `init-keys` **prompts (hidden) twice for each of the three issuers**, a separate password each. It saves encrypted keys in `issuer-tool/keys/`, readable only by your Windows account and never committed. It never overwrites an existing key.

Each demo session:

1. Terminal 1, in `contracts/`: `npm run node` (leave it running).
2. Terminal 2, in `contracts/`: `npm run deploy:local`, then `npm run register-issuers:local` (no prompts; two admins register the three issuer keys and retire the placeholders).
3. Terminal 2, in `issuer-tool/`, issue to a student wallet address. Each command **prompts (hidden) for that issuer's password**. Until the wallet screen exists, any test address works, for example one printed by `.venv\Scripts\python.exe -c "from eth_account import Account; print(Account.create().address)"`.

```powershell
.venv\Scripts\python.exe -m issuer_tool issue enrollment --holder <wallet address> --student-id TEST-0001 --days 120 --department "Computer Science"
.venv\Scripts\python.exe -m issuer_tool issue safety-training --holder <wallet address> --student-id TEST-0001 --days 180 --training general-lab-safety
.venv\Scripts\python.exe -m issuer_tool issue lab-permission --holder <wallet address> --student-id TEST-0001 --days 90 --lab lab-101 --role student
.venv\Scripts\python.exe -m issuer_tool verify credentials\<file printed by issue>.json
.venv\Scripts\python.exe -m issuer_tool revoke credentials\<file printed by issue>.json
```

`revoke` **prompts (hidden) for that issuer's password** only after the chain confirms the credential is this machine's issuer's and not yet revoked, then reports success only once the revocation is mined; the next tap is denied. `register-issuers:local` gives the issuer keys local test ETH for this. Staff can see a credential's state with `POST /credentials/status`. Credentials are saved in `issuer-tool/credentials/` (never committed). `verify` needs the node running and passes only if the signature is valid for this chain and contract, the credential is within its dates, and the chain says its issuer is active and has not revoked it.

**After the node restarts:** all chain state is gone (issuers, hours, revocations). Run `deploy:local` and `register-issuers:local` again and issue fresh credentials. Each deployment gets its own random salt, and a credential only verifies against the deployment whose salt it was signed with, so credentials from a deployment with a different salt are refused, revoked or not, even at the same chain id and contract address. The issuer keys themselves stay valid.

## Audit recorder

The backend writes each attempt's hash on chain with its own recorder key. One-time setup, from `backend/`:

```powershell
.venv\Scripts\python.exe scripts\create_recorder_key.py
```

It **prompts (hidden) twice for a recorder password** and saves an encrypted key in `backend/keys/` (never committed, readable only by your Windows account). Each demo session, after `deploy:local`, run `npm run register-recorder:local` in `contracts/` (no prompts; two admins register the recorder and it gets local test ETH for gas). When the backend starts it **prompts once for the recorder password**. Start the backend from PowerShell or cmd, as one worker process. Without a recorder key every door attempt is denied; a wrong password, a key other accounts can read, or no interactive terminal stops startup.

## Demo screens

Needs Node.js 26 LTS. From `frontend/`, in PowerShell or cmd:

```powershell
npm install
npm test
npm run dev
```

With the node, contracts, recorder and backend running, open `http://127.0.0.1:5173`. Each student's wallet key exists only in that page: copy its address, issue the three credentials to it with the issuer tool (using that student's `--student-id`), then import the files. Reloading the page or pressing Reset wallet makes a new key, so credentials must be issued again.

## Live check

One command runs the demo flow end to end with throwaway keys and fictional data: a fresh local chain, the backend, issued credentials, an allowed tap, a confirmed revocation and a denied tap, all through the frontend's own wallet code, then a throwaway admin and issuer sign in to check the staff history, the admin-only audit check and sign-out. From the repo root in PowerShell, after the setup above (both venvs, `npm install` in `contracts/` and `frontend/`, the database) and with ports 8545 and 8000 free:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\live-check\run.ps1
```

`-ExecutionPolicy Bypass` applies to this one run only. It stops only what it started, removes only the database rows it added (including its two staff accounts), restores `contracts/deployments/localhost.json`, and deletes its temp folder.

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

Roadmap step 10b: check the staff portal screens by eye in a real browser. Step 10c adds the credential status screen.
