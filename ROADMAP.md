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

## Steps
- [x] 1. Backend skeleton in `backend/` with GET /health and one test.
  Verify: the test passes, and the running server answers /health with 200.
- [ ] 2. Decide how admins and issuers authenticate (open question).
  Verify: decision recorded here before any admin endpoint is built.
- [ ] 3. PostgreSQL setup and tables for challenges and access attempts.
  Verify: tables are created by a repeatable command, and tests pass against a local database.
- [ ] 4. Challenge endpoint: issue a one-time challenge, expire it after 30 seconds, consume it once.
  Verify: tests for expiry, reuse and simultaneous use.
- [ ] 5. Hardhat project and contracts for the issuer registry (with each issuer's
  allowed credential type), revocations, lab policy and audit hashes.
  Verify: Hardhat tests pass on the local chain.
- [ ] 6. Credential issuance: EIP-712 types, issuer signing, delivery to the wallet.
  Verify: tests for valid signatures and for an issuer signing the wrong type.
- [ ] 7. Access check endpoint: challenge signature, issuer authority, credential
  signatures, ownership, expiry, revocation, correct lab and allowed hours. Log
  every attempt to PostgreSQL and its audit hash to the chain.
  Verify: allow and deny tests for every check, plus forgery, replay,
  unavailable chain or database, and log tampering.
- [ ] 8. Revocation flow for issuers.
  Verify: a revoked credential is denied on the next attempt.
- [ ] 9. React screens: student wallet, door station, issuer and admin portal.
  Verify: each screen works against the local backend.
- [ ] 10. First demo end to end.
  Verify: issue three, allow, revoke one, deny, with matching database rows and audit hashes.

## Later
Ideas that came up mid-build. Not started until moved into Steps.

## Done
- 2026-10-28: Step 1. Backend skeleton in `backend/` with GET /health and one passing test; running server answered /health with 200.
