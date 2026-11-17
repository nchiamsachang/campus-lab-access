# Roadmap: Campus Lab Access

## Goal
A local demo of campus lab access. A student wallet holds three EIP-712 signed
credentials: enrollment (department), safety training (safety office) and lab
permission (faculty sponsor). At the door station the student signs a one-time
challenge. The FastAPI backend checks everything and allows or denies entry.
PostgreSQL stores detailed access attempts. A local Hardhat chain stores trusted
issuers, revocations, lab policy and audit hashes.

First demo: issue all three credentials, allow entry, revoke one, deny the next attempt.

## Out of scope
- Real door hardware and campus system integrations.
- Real people or personal data. Fictional users only.
- Hosting or deployment. Local development only.
- Public testnets or mainnet.
- API keys, passwords or JWT login replacing the wallet challenge for students.

## Decisions
- 2026-10-28: Stack is React, Python 3.13 with FastAPI, PostgreSQL, Solidity with
  Hardhat, and web3.py. Reason: the team's planned stack.
- 2026-10-28: Credentials use EIP-712 signatures and live in the student wallet.
  Students prove wallet ownership by signing a one-time door challenge.
- 2026-10-28: Each issuer may issue only its authorized credential type.
- 2026-10-28: Challenges expire after 30 seconds and are single use, including
  under simultaneous requests.
- 2026-10-28: Fail closed. Deny entry whenever a required check cannot complete.
- 2026-10-28: Data placement. PostgreSQL: off-chain records and access attempts.
  Chain: trusted issuers, revocations, lab policy, audit hashes. No personal
  details on-chain. Private keys never in source control or logs.
- 2026-10-28: Backend code lives in `backend/`. GET /health has no database dependency.
- 2026-11-16: Admins and issuers sign in to the software with a username and
  password, like the campus portal. Wallet signatures are only for opening doors.
  Passwords are stored hashed with an established library, never in plain text.
  Open for step 7: where issuer signing keys live, since issuers no longer sign
  in with a wallet.

## Steps
- [x] 1. Backend skeleton in `backend/` with GET /health and one test.
  Verify: the test passes, and the running server answers /health with 200.
- [x] 2. Decide how admins and issuers authenticate.
  Verify: decision recorded here before any admin endpoint is built.
- [x] 3. PostgreSQL setup and tables for staff accounts, challenges and access attempts.
  Verify: tables are created by a repeatable command, and tests pass against a local database.
- [x] 4. Staff login: username and password for admins and issuers, hashed
  passwords, and a session that protects admin and issuer endpoints.
  Verify: tests for correct login, wrong password, unknown user, and a protected
  endpoint refusing a request with no session.
- [x] 5. Challenge endpoint: issue a one-time challenge, expire it after 30 seconds, consume it once.
  Verify: tests for expiry, reuse and simultaneous use.
- [ ] 6. Hardhat project and contracts for the issuer registry (with each issuer's
  allowed credential type), revocations, lab policy and audit hashes.
  Verify: Hardhat tests pass on the local chain.
- [ ] 7. Credential issuance: EIP-712 types, issuer signing, delivery to the wallet.
  Verify: tests for valid signatures and for an issuer signing the wrong type.
- [ ] 8. Access check endpoint: challenge signature, issuer authority, credential
  signatures, ownership, expiry, revocation, correct lab and allowed hours. Log
  every attempt to PostgreSQL and its audit hash to the chain.
  Verify: allow and deny tests for every check, plus forgery, replay,
  unavailable chain or database, and log tampering.
- [ ] 9. Revocation flow for issuers.
  Verify: a revoked credential is denied on the next attempt.
- [ ] 10. React screens: student wallet, door station, issuer and admin portal.
  Verify: each screen works against the local backend.
- [ ] 11. First demo end to end.
  Verify: issue three, allow, revoke one, deny, with matching database rows and audit hashes.

## Later
Ideas that came up mid-build. Not started until moved into Steps.
- Limit repeated failed logins per username.
- Set the Secure flag on the session cookie if the demo is ever served over HTTPS.
- Limit how often a door station can request challenges, and clear out old used or expired ones.

## Done
- 2026-10-28: Step 1. Backend skeleton in `backend/` with GET /health and one passing test; running server answered /health with 200.
- 2026-11-16: Step 2. Admins and issuers use username and password; wallets only open doors. Staff login added as step 4.
- 2026-11-16: Step 3. PostgreSQL 17 with Alembic migration 0001 for staff_accounts, challenges and access_attempts; 20 tests pass against the local test database.
- 2026-11-17: Step 4. Staff login with argon2 password hashes and 8-hour sessions stored as token hashes in staff_sessions (migration 0002). Login, logout, /auth/me and admin-only /admin/staff; database errors deny with 503. 38 tests pass, plus a live login check against the running server.
- 2026-11-17: Step 5. POST /challenges issues a random 32-byte nonce for a lab, expiring 30 seconds later by the database clock. consume_challenge uses it once with a single atomic update and reports why a challenge is refused (unknown, other lab, expired, already used). 53 tests pass; the 8-way simultaneous use test passed 20 of 20 runs; a live run confirmed reuse and real 30-second expiry are refused.
