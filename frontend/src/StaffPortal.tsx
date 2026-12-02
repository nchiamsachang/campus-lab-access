import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";

import {
  fetchAttempts,
  fetchAuditCheck,
  login,
  logout,
  me,
  type AttemptLog,
  type AuditCheck,
  type Outcome,
  type StaffUser,
} from "./api";

export const OUTCOME_LABELS: Record<Outcome, string> = {
  unlocked: "Unlocked",
  denied: "Denied",
  unknown: "Unknown (no final result saved)",
  unverified: "Unverified (chain could not be read)",
  inconsistent: "Inconsistent (saved unlock not supported by the audit)",
  unreadable: "Unknown",
};

const doorText = (opened: boolean | null) => (opened === null ? "not known" : opened ? "opened" : "stayed locked");
const orDash = (value: string | null) => value ?? "-";

type Phase = "loading" | "signed-out" | "signed-in";

export default function StaffPortal() {
  const [phase, setPhase] = useState<Phase>("loading");
  const [staff, setStaff] = useState<StaffUser | null>(null);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [signInMessage, setSignInMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [log, setLog] = useState<AttemptLog | null>(null);
  const [logMessage, setLogMessage] = useState<string | null>(null);
  const [attemptId, setAttemptId] = useState("");
  const [audit, setAudit] = useState<AuditCheck | null>(null);
  const [auditMessage, setAuditMessage] = useState<string | null>(null);
  // each sign-in, sign-out or 401 starts a new session number, so a late answer from an older one is dropped
  const session = useRef(0);
  const refreshNumber = useRef(0);
  const checkNumber = useRef(0);

  const clearStaffData = useCallback(() => {
    setStaff(null);
    setLog(null);
    setLogMessage(null);
    setAudit(null);
    setAuditMessage(null);
    setAttemptId("");
  }, []);

  // any 401 means the session is gone
  const endSession = useCallback((message: string) => {
    session.current += 1;
    clearStaffData();
    setSignInMessage(message);
    setPhase("signed-out");
  }, [clearStaffData]);

  const refresh = useCallback(async () => {
    const mine = session.current;
    const number = ++refreshNumber.current;
    setLogMessage(null);
    const result = await fetchAttempts();
    if (mine !== session.current || number !== refreshNumber.current) return;
    if (result.kind === "ok") {
      setLog(result.value);
    } else if (result.kind === "signed-out") {
      endSession("Your session ended, sign in again.");
    } else {
      // a failed refresh never leaves old rows on screen
      setLog(null);
      setLogMessage(result.message);
    }
  }, [endSession]);

  useEffect(() => {
    const mine = ++session.current;
    me().then((result) => {
      if (mine !== session.current) return;
      if (result.kind === "ok") {
        clearStaffData();
        setStaff(result.value);
        setPhase("signed-in");
        void refresh();
      } else {
        setSignInMessage(result.kind === "signed-out" ? null : result.message);
        setPhase("signed-out");
      }
    });
    return () => {
      session.current += 1;
    };
  }, [refresh, clearStaffData]);

  async function signIn(event: FormEvent) {
    event.preventDefault();
    const entered = { username, password };
    // the password leaves state as soon as it is sent, whatever the answer
    setPassword("");
    setBusy(true);
    setSignInMessage(null);
    const mine = ++session.current;
    const result = await login(entered.username, entered.password);
    if (mine !== session.current) return;
    setBusy(false);
    if (result.kind === "ok") {
      clearStaffData();
      setStaff(result.value);
      setPhase("signed-in");
      void refresh();
    } else {
      setSignInMessage(result.message);
    }
  }

  async function signOut() {
    const mine = ++session.current;
    clearStaffData();
    setSignInMessage(null);
    setPhase("signed-out");
    const result = await logout();
    if (mine !== session.current) return;
    if (result.kind !== "ok" && result.kind !== "signed-out") {
      setSignInMessage(`Signed out here, but the backend did not confirm it (${result.message}). The server session may still be active.`);
    }
  }

  async function checkAttempt(event: FormEvent) {
    event.preventDefault();
    setAudit(null);
    // a new submit, even an invalid one, drops any check still in flight
    const number = ++checkNumber.current;
    const trimmed = attemptId.trim();
    const id = Number(trimmed);
    if (!/^[1-9]\d*$/.test(trimmed) || !Number.isSafeInteger(id)) {
      setAuditMessage("Enter the attempt number as a whole number above zero.");
      return;
    }
    setAuditMessage(null);
    const mine = session.current;
    const result = await fetchAuditCheck(id);
    if (mine !== session.current || number !== checkNumber.current) return;
    if (result.kind === "ok") {
      setAudit(result.value);
    } else if (result.kind === "signed-out") {
      endSession("Your session ended, sign in again.");
    } else {
      setAuditMessage(result.message);
    }
  }

  if (phase === "loading") {
    return <main className="layout"><p className="notice" role="status">Checking for a staff session...</p></main>;
  }

  if (phase === "signed-out" || staff === null) {
    return (
      <main className="layout">
        <header>
          <h1>Staff portal</h1>
          <p className="sub">Sign in with a staff account to see the access history</p>
        </header>
        <section className="panel">
          <h2>Staff sign-in</h2>
          <form className="stack" onSubmit={signIn}>
            <label>
              Username
              <input type="text" value={username} autoComplete="username" onChange={(e) => setUsername(e.target.value)} />
            </label>
            <label>
              Password
              <input type="password" value={password} autoComplete="current-password" onChange={(e) => setPassword(e.target.value)} />
            </label>
            <button type="submit" disabled={busy || !username || !password}>Sign in</button>
          </form>
          {signInMessage && <p className="notice" role="alert">{signInMessage}</p>}
        </section>
      </main>
    );
  }

  return (
    <main className="layout">
      <header>
        <h1>Staff portal</h1>
        <p className="sub">
          Signed in as <strong>{staff.username}</strong>, role {staff.role}
        </p>
        <button type="button" className="secondary" onClick={signOut}>Sign out</button>
        <p className="sub">Switching to the door demo does not sign you out. Press Sign out when you are done.</p>
      </header>

      <section className="panel wide">
        <h2>Access history</h2>
        <button type="button" className="secondary" onClick={() => void refresh()}>Refresh</button>
        {log && !log.chain_checked && (
          <p className="banner" role="alert">
            The chain could not be read, so no unlock below is verified.
          </p>
        )}
        {logMessage && <p className="notice" role="alert">Could not load the history ({logMessage}).</p>}
        {log && log.attempts.length === 0 && <p className="notice">No attempts yet.</p>}
        {log && log.attempts.length > 0 && (
          <div className="scroll">
            <table>
              <thead>
                <tr>
                  <th>Time</th><th>Lab</th><th>Test ID</th><th>Wallet</th><th>Reason</th>
                  <th>Audit status</th><th>Verdict</th><th>Outcome</th><th>Door</th>
                </tr>
              </thead>
              <tbody>
                {log.attempts.map((a) => (
                  <tr key={a.id}>
                    <td>{a.attempted_at}</td>
                    <td>{orDash(a.lab_id)}</td>
                    <td>{orDash(a.student_id)}</td>
                    <td className="mono">{orDash(a.wallet)}</td>
                    <td>{a.reason}</td>
                    <td>{a.audit_status}</td>
                    <td>{a.verdict}</td>
                    <td className={`outcome ${a.outcome}`}>{OUTCOME_LABELS[a.outcome]}</td>
                    <td>{doorText(a.door_opened)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {staff.role === "admin" && (
        <section className="panel">
          <h2>Audit check</h2>
          <form className="stack" onSubmit={checkAttempt}>
            <label>
              Attempt number
              <input type="text" inputMode="numeric" value={attemptId} onChange={(e) => setAttemptId(e.target.value)} />
            </label>
            <button type="submit">Check attempt</button>
          </form>
          {auditMessage && <p className="notice" role="alert">{auditMessage}</p>}
          {audit && (
            <dl className="details" aria-label="audit check result">
              <dt>Attempt</dt><dd>#{audit.attempt_id}</dd>
              <dt>Verdict</dt><dd>{audit.verdict}</dd>
              <dt>Audit status</dt><dd>{audit.audit_status}</dd>
              <dt>Outcome</dt><dd>{OUTCOME_LABELS[audit.outcome]}</dd>
              <dt>Door</dt><dd>{doorText(audit.door_opened)}</dd>
              <dt>Note</dt><dd>{audit.note ?? "none"}</dd>
              <dt>Recomputed hash</dt><dd className="mono">{orDash(audit.recomputed_hash)}</dd>
              <dt>Stored hash</dt><dd className="mono">{orDash(audit.stored_hash)}</dd>
              <dt>On-chain hash</dt><dd className="mono">{orDash(audit.on_chain_hash)}</dd>
            </dl>
          )}
        </section>
      )}
    </main>
  );
}
