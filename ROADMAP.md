# Roadmap: Campus Lab Access

## Goal
A local demo of campus lab access on one laptop. Each fictional student has a
wallet holding three EIP-712 signed credentials: enrollment (department), safety
training (safety office) and lab permission (faculty sponsor). The presenter picks
a student and presses "Simulate BearCard Tap". The student's simulated wallet signs
a one-time challenge, and the FastAPI backend checks the credentials, lab hours and
on-chain revocations, then the simulated door shows Unlocked or Access denied.
PostgreSQL stores detailed access attempts. A local Hardhat chain stores trusted
issuers, revocations, lab policy and audit hashes. An activity log shows each
attempt and whether its audit hash is confirmed on-chain.

Main demo: grant entry with valid credentials, revoke the safety training
credential on-chain, wait for confirmation, then deny the next simulated tap.

## Out of scope
- Card readers, NFC, QR scanning, phones and physical locks. The demo needs only one laptop.
- Real BearCard numbers and any UCA system integration. Future work, see Later.
- Real people or personal data. Fictional users only.
- Hosting or deployment. Local development only.
- Public testnets or mainnet.
- API keys, passwords, JWT login or a bare test ID replacing the wallet challenge for students.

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
  Where issuer signing keys live was left open here and is settled on 2026-11-18.
- 2026-11-18: Demo setup. One laptop, no card reader, phone, physical lock or UCA
  system. A selector picks a fictional student, and "Simulate BearCard Tap" submits
  that student's fictional test ID with the lab ID. Reader hardware and QR scanning
  are no longer milestones.
- 2026-11-18: Security boundary. Selecting a test ID only simulates identity input.
  It does not prove a real card tap or wallet ownership, so the backend never grants
  entry on a test ID alone. Entry still requires a valid signature over a fresh
  one-time challenge from the wallet named in all three credentials, and the test ID
  in the enrollment credential must match the tapped ID.
- 2026-11-18: Effect on the wallet challenge. The 2026-10-28 decision assumed the
  student signs on their own device. In the demo a simulated wallet on the same
  laptop holds fictional test keys and signs for the selected student. The
  challenge-response check is kept in full on the backend, but the demo shows that
  the backend verifies possession of the right key, not that a separate person or
  device was at the door. A real phone wallet stays under Later.
- 2026-11-18: Simulated wallet signs in the browser; the backend only verifies.
  Test keys are generated in the browser and held in memory for the demo session
  only, never in localStorage, sessionStorage, source code, logs or API requests.
  Reloading or resetting the wallet creates a new address, so credentials must be
  issued again for that address. The key is visible to anyone with the browser's devtools
  and to any script on the page, which is acceptable only because it is a fictional demo key.
- 2026-11-18: Issuers sign with a separate local issuer tool, using a distinct
  generated test key for the department, safety office and faculty sponsor. Issuer
  keys never enter the frontend or the access-verification service. Revocations are
  sent with the same tool, so the portal shows status but holds no keys.
- 2026-11-18: Issuer key storage (built in step 7). One encrypted Ethereum keystore
  file per issuer, each with its own password, entered at a hidden prompt. Key files
  are untracked and readable only by the current Windows user. Passwords are never
  stored beside the files or passed as command-line arguments.
- 2026-11-18: What the one-laptop demo shows: signature verification and separate
  issuer roles. It does not show independent devices or organizations.
- 2026-11-18: Recorder account (built in step 8). The backend writes audit hashes
  with its own key in a separate encrypted keystore, unlocked at an interactive
  prompt when the backend starts for the local demo. The decrypted key stays in
  process memory only. On-chain it can only append audit hashes.
- 2026-11-18: Two-admin approval, recorded here because this roadmap was missing
  it. Changes to admins, issuers, the recorder or lab hours take effect only after
  two different admins approve the same change within 24 hours. Removing a role's
  lab hours only tightens access and needs one admin.
- 2026-11-18: All three credential types are always required. No lab setting can
  lower that. Deployment needs an issuer for each type, every admin, issuer and
  recorder address must be different, and the last issuer of a type cannot be removed.
- 2026-11-18: Revocations are scoped to the issuer address that sent them. A check
  asks whether a credential was revoked by its own issuer, so another issuer
  submitting the same hash changes nothing. The credential type comes from the
  issuer registry, never from a label the caller supplies.
- 2026-11-25: Credential format `campus-lab-credential/1`. EIP-712 domain
  {name "CampusLabAccess", version "1", chainId, verifyingContract = the
  CampusLabAccess address, salt = the contract's deploymentSalt}. One struct per type (EnrollmentCredential,
  SafetyTrainingCredential, LabPermissionCredential) sharing credentialId (random
  bytes32), credentialType (0, 1, 2 as on chain), issuer, holder (student wallet),
  studentId (fictional, TEST- plus 4 to 8 digits), validFrom and validUntil (Unix
  seconds, at most 366 days apart). Type fields: department; trainingId; labId and
  accessRole (hashed with keccak256 to match the contract's lab and role ids). The
  credential hash is the EIP-712 digest, which step 9 revokes on-chain. Verifiers use
  the built-in types, never types read from a file.
- 2026-11-18: Role-based lab hours. Each lab has hours per access role, in
  America/Chicago local time (Conway, Arkansas). Days run Monday to Sunday; the
  opening minute is inclusive and the closing minute exclusive, within one day (no
  overnight windows). The contract does not read a clock for hours: it only checks
  the weekday and minute it is given. The backend derives that from its own clock
  with a time-zone-aware conversion to America/Chicago, never from browser-supplied
  time or a fixed UTC offset. A missing or removed schedule denies. The student's role comes
  from the lab permission credential (step 7).
- 2026-11-25: Credentials are tied to one deployment. The deploy script passes a fresh
  random bytes32 input, the contract mixes it with its block (chain id, address, number,
  timestamp, prevrandao) and stores the result immutably as `deploymentSalt` (public, an
  id and not a key), so even a reused input gives a new salt. It is the EIP-712 domain salt. Issuance and verification read
  the salt from the deployed contract and refuse a deployment file that disagrees.
  Credentials without a salt are refused, with no fallback, and signature checks always
  need an expected domain. Chain reads in one check are pinned to one block and refused if
  that block's hash changes meanwhile; issuance re-checks the chain after the password
  prompt. A chain reset still loses all chain state (issuers, hours, revocations). A
  credential only verifies against the deployment whose salt it was signed with, so any
  deployment with a different salt rejects it, even at the same chain id and address with
  the same issuer keys.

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
- [x] 6. Hardhat project in `contracts/` with one `CampusLabAccess` contract: two-admin
  approvals, issuer registry, issuer-scoped revocations, role-based lab hours and an
  append-only audit log. Verify with Hardhat tests on the local chain, an allow and a
  deny case for each rule:
  - A change runs only when a second, different admin approves the same values within
    24 hours. One admin alone, the same admin twice, a non-admin, different values, an
    expired approval, or an approval from a since-removed admin never runs it.
    Removing a role's hours runs with one admin. An admin can cancel only their own
    approval. A call that only records an approval still succeeds, so the issuer tool
    and portal must confirm a change by its ChangeExecuted event.
    Setting or removing a role's hours voids older pending hours approvals for that
    lab and role, so they cannot restore removed hours without fresh approval.
    `npm run typecheck` passes on the tests and deploy script.
  - Deployment rejects fewer than two admins, a missing issuer type, a zero address or
    any address reused across roles. Adding an issuer under a second type, or removing
    the last issuer of a type or the second-to-last admin, is rejected.
  - Only an active issuer can revoke; `isRevoked(issuer, hash)` ignores revocations
    sent by any other issuer; revocations cannot be undone.
  - Hours: the opening minute is allowed, the closing minute and the minute before
    opening are denied, other days and unknown roles are denied, and schedules with no
    days, invalid days, opening not before closing, or closing after midnight are rejected.
  - The recorder can append audit hashes but cannot manage admins, issuers or the
    recorder, change hours, or revoke. Audit entries cannot be zero or overwritten.
  - Nothing personal is stored or emitted, and a deploy script runs against a local node.
- [x] 7. Credential issuance with the local issuer tool in `issuer-tool/`: one encrypted
  keystore per issuer (department, safety office, faculty sponsor), EIP-712 credentials
  for enrollment, safety training and lab permission, exported as local JSON files, and
  `npm run register-issuers:local` to swap the placeholder issuers for these keys
  through two-admin approval (recorder placeholder kept until step 8).
  Verify: signatures recover the issuer in Python and in ethers, with matching digests;
  any edited field, another chain or contract, or another signer is refused; an issuer
  outside its type, an unregistered or removed issuer, an unreachable chain, the wrong
  chain id, a missing contract or a non-local RPC signs nothing; invalid fields and
  validity periods are refused; wrong passwords, reused passwords and overwrites are
  refused; key and credential files are limited to the current Windows account; signatures
  must be canonical (low s) as ethers requires; `verify` also needs the chain to confirm
  the issuer is active and has not revoked the credential; registration resumes a
  half-finished approval and retires earlier issuer keys.
- [x] 8a. Access check for a simulated tap: `POST /access/check` takes the lab, test ID,
  wallet, a DoorChallenge signature (EIP-712, same salted domain as the credentials) and
  the three credentials. Checks: challenge (atomic, single use, this lab), challenge
  signature from the wallet, each credential's signature against the salt read from the
  contract, issuer active for its type and not revoked on chain, the same wallet and test
  ID in all three, validity dates, lab permission for this lab, and the role's hours.
  Every attempt is logged to PostgreSQL with its reason; any error denies.
  Verify: allow and deny tests for every check, plus a test ID tapped with no signature,
  a signature from another student's wallet, a signature over another nonce or lab, a
  replayed signature, forgery, unavailable chain or database, and credentials the issuer
  tool itself signed.
  Lab hours: take the time from the backend's own clock, convert it to America/Chicago
  with a time-zone database (Python zoneinfo, which needs the tzdata package on
  Windows), and pass the weekday and minute to `isWithinHours`. Ignore any time in the
  request. A revert or missing schedule denies. Tests: opening minute allowed, closing
  minute and the minute before opening denied, midnight and the day change, the
  spring-forward day (02:00 to 02:59 does not exist) and the fall-back day (01:00 to
  01:59 happens twice) checked against local hours, and a request-supplied time ignored.
- [x] 8b. Audit hashes: the recorder key in an encrypted keystore unlocked at backend
  startup, registered through two-admin approval; each attempt's hash written on chain
  with a pending, confirmed or failed status; the door opens only when the audit hash is
  confirmed.
  Verify: confirmed and failed audit paths, an allow turned into a deny when the audit
  cannot be written, the recorder limited to appending, and log tampering detected by
  recomputing a row's hash against the chain.
  Chain clients check ChangeExecuted and the resulting state, not just a successful receipt.
- [x] 9. Revocation: an issuer revokes a credential on-chain with the issuer tool,
  and the backend and portal report it revoked only after the transaction is confirmed.
  Verify: the next tap after confirmation is denied, and an unreachable chain denies.
- [x] 10a. React demo screens in `frontend/` (TypeScript, Vite): fictional student selector,
  simulated wallet per student (keys generated in the browser, held in memory only),
  importing the issuer tool's credential files into it, "Simulate BearCard Tap", and a
  simulated door showing Unlocked or Access denied with the reason and audit status.
  Verify: the wallet's DoorChallenge signatures are accepted by the backend; imports for
  another wallet, test ID or deployment are refused; nothing is written to browser
  storage; a live tap through the real backend unlocks with valid credentials and is
  denied after a revocation.
- [ ] 10b. Staff portal: sign-in and sign-out, activity log with audit status and the
  door outcome (staff only), and the admin audit check.
  Verify: each screen works against the local backend and chain, and staff-only data
  never appears without a session.
  Progress 2026-12-02: built (`StaffPortal.tsx`, `Root.tsx` view switch, staff-only
  `GET /staff/attempts`). 182 backend and 64 frontend tests pass, typecheck and build
  pass; the live check now also signs in a throwaway admin and issuer through the
  frontend's api code, checks the history outcomes, the admin-only audit routes
  (an issuer gets 403) and that a signed-out or replayed session is refused. Left
  open until the screens are checked by eye in a real browser.
- [ ] 10c. Credential status screen for staff.
  Verify: it works against the local backend and chain for staff only.
- [ ] 10d. Demo polish asked for on 2026-12-02: live credential status on the door screen
  (public read-only `POST /door/status`), the backend's Chicago time and today's on-chain
  hours, the fictional `lab-closed-demo` for an hours denial, one folder per issuance in
  `issue.ps1`, and Check audit on each staff history row.
  Verify: a confirmed revocation shows without a tap; polling keeps the wallet, credentials
  and last tap result; a chain failure clears green; stale answers are dropped; the closed
  lab denies for the hours; issuance folders stay separate; row audits respect roles.
  Progress 2026-12-02: 200 backend and 88 frontend tests, typecheck, build and the live
  check pass. Left open until checked by eye in a real browser and with a real `issue.ps1` run.
  Same day: the screens were restyled as a UCA-inspired portal (presentation only) and
  `issue.ps1` no longer opens Explorer; 91 frontend tests, typecheck and build pass.
  Added the fictional `lab-open-demo` (open every minute, two-admin approval at start)
  as the default lab, and removed the on-screen explainer.
- [ ] 11. Main demo end to end.
  Verify: allow with valid credentials, revoke training on-chain, wait for
  confirmation, deny the next tap, with matching database rows and confirmed audit hashes.

## Later
Ideas that came up mid-build. Not started until moved into Steps.
- Limit repeated failed logins per username.
- Set the Secure flag on the session cookie if the demo is ever served over HTTPS.
- Limit how often a door station can request challenges, and clear out old used or expired ones.
- Students use their own Bear ID in our wallet app, only with UCA approval.
- A QR code at the lab opens a booking website, like booking a library room. It does not open the door or start the wallet.
- A physical lock or relay driven by the door result.
- Fresh-machine setup: a checked setup script or README section, tried on a clean computer. Not needed while the demo runs on Nathan's laptop.

## Done
- 2026-10-28: Step 1. Backend skeleton in `backend/` with GET /health and one passing test; running server answered /health with 200.
- 2026-11-16: Step 2. Admins and issuers use username and password; wallets only open doors. Staff login added as step 4.
- 2026-11-16: Step 3. PostgreSQL 17 with Alembic migration 0001 for staff_accounts, challenges and access_attempts; 20 tests pass against the local test database.
- 2026-11-17: Step 4. Staff login with argon2 password hashes and 8-hour sessions stored as token hashes in staff_sessions (migration 0002). Login, logout, /auth/me and admin-only /admin/staff; database errors deny with 503. 38 tests pass, plus a live login check against the running server.
- 2026-11-17: Step 5. POST /challenges issues a random 32-byte nonce for a lab, expiring 30 seconds later by the database clock. consume_challenge uses it once with a single atomic update and reports why a challenge is refused (unknown, other lab, expired, already used). 53 tests pass; the 8-way simultaneous use test passed 20 of 20 runs; a live run confirmed reuse and real 30-second expiry are refused.
- 2026-11-19: Step 6. Hardhat 3.22.0 project in `contracts/` on Node.js 26 LTS with one CampusLabAccess contract (solc 0.8.28): two-admin approvals with a 24-hour window and cancel, issuer registry with all three types required and distinct role addresses, issuer-scoped revocations, role-based lab hours in America/Chicago, and an append-only audit log for the recorder. 52 Hardhat tests pass; five deliberate contract breaks were each caught by the tests; an independent read-only review found no high-severity issues and its test gaps were added; the deploy script set both lab-101 schedules on a fresh local node and refuses other networks.
- 2026-11-25: Step 6 cleanup. TypeChain bindings and `npm run typecheck`; hours approvals tied to a per lab and role epoch so removed hours need fresh approval; deploy script checks ChangeApproved, then ChangeExecuted for the same action, then the stored hours. 58 Hardhat tests pass, typecheck passes, fresh deploy to a node bound to 127.0.0.1 succeeded.
- 2026-11-25: Step 7. Issuer tool in `issuer-tool/` (web3 8.0.0, eth-account 0.14.0): encrypted per-issuer keystores limited to the Windows account, EIP-712 credentials in format `campus-lab-credential/1`, on-chain issuer check before any password prompt, and `npm run register-issuers:local` for two-admin registration. 109 issuer tool tests (including a private Hardhat node and ethers cross-checks) and 65 contract tests pass; a live run issued and verified all three credentials, resumed a half-finished registration and refused a retired key's credential.
- 2026-11-25: Step 7 follow-up. Per-deployment `deploymentSalt` in the contract and the EIP-712 domain; reset regression shows old revoked and unrevoked credentials refused after a redeploy at the same chain id and address, new ones accepted, and a copied salt breaking the signature. 122 issuer tool tests, 67 contract tests and typecheck pass; live deploy cycles confirmed it.
- 2026-11-30: Step 8a. `POST /access/check` with an EIP-712 DoorChallenge on the salted domain, verify-only credential copy in the backend, chain reads pinned to one block with an 8 second budget, Chicago hours from the backend clock, and every attempt logged (migration 0003: student_id, identity_verified, nullable lab_id). 117 backend tests pass, six deliberately disabled checks were each caught, an independent review's findings were fixed, and a live run allowed a valid tap and denied a replay, an unsigned tap, an imposter wallet and a malformed body.
- 2026-11-30: Step 8b. Recorder key from `scripts/create_recorder_key.py`, unlocked once at startup and registered with `npm run register-recorder:local`; every attempt hashed with a private random salt and written on chain under a salt-derived key; the door opens only when the audit is confirmed and the challenge is still valid, and that final result is saved as door_result (migration 0005) before it is answered; `GET /admin/audit/{id}` and the `GET /admin/audit` sweep detect edited, deleted and falsely confirmed rows and report the outcome as unlocked, denied, unknown, unverified or inconsistent (migration 0004 and 0005). 164 backend tests pass; the door gate and the stored-outcome rule were caught when disabled; an independent review's findings were fixed; a live run confirmed audits for every tap and detected a hand-edited row.
- 2026-11-30: Step 9. `python -m issuer_tool revoke` revokes a credential this machine's issuer signed, checking the deployment, signer, issuer status, earlier revocation, waiting transactions and gas before the password, and reports success only once the event and state are confirmed in a mined block; `register-issuers:local` funds issuer keys; staff-only `POST /credentials/status` reads confirmed chain state. 135 issuer tool and 171 backend tests pass, including a revocation held unmined (still allowed) then mined (denied); an independent review's findings were fixed; a live run allowed a tap, revoked the safety training credential, and denied the next tap.
- 2026-11-30: Step 10a. `frontend/` with React 19, TypeScript and Vite: fictional student selector, in-memory wallet per student, import of issuer-tool credential files checked with the backend's own type definitions from `GET /deployment`, Simulate BearCard Tap, and a door showing Unlocked or Access denied with the reason and audit status. 18 frontend tests (nothing written to browser storage), backend tests and an independent review's fixes; a live run through the real backend allowed a tap and denied the next after a confirmed revocation. Not checked by eye in a real browser yet.
