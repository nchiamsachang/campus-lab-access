import { useCallback, useEffect, useRef, useState, type ChangeEvent } from "react";

import { fetchDeployment, fetchDoorStatus, tap, type CredentialState, type DoorStatus, type LabClock, type TapResult } from "./api";
import { LAB_LABELS, LABS, STUDENTS } from "./config";
import { ImportError, KINDS, StudentWallet, type CredentialKind, type Deployment } from "./wallet";

type DoorState =
  | { kind: "idle" }
  | { kind: "checking" }
  | { kind: "result"; result: TapResult; testId: string; labId: string }
  | { kind: "error"; message: string; testId: string; labId: string };

// what the indicators show; it never changes the last tap result
type StatusView = {
  phase: "checking" | "ok" | "unavailable";
  states: Partial<Record<CredentialKind, CredentialState>>;
  permission: DoorStatus["permission"];
  hours: DoorStatus["hours"] | null;
  clock: LabClock | null;
  lastChecked: string | null;
  message: string | null;
};

const ORDER = Object.keys(KINDS) as CredentialKind[];
const CHECKING: StatusView = { phase: "checking", states: {}, permission: null, hours: null, clock: null, lastChecked: null, message: null };

const ROW_LABELS: Record<CredentialKind, string> = {
  EnrollmentCredential: "Enrollment",
  SafetyTrainingCredential: "Safety Training",
  LabPermissionCredential: "Lab Permission",
};

const STATE_LABELS: Record<CredentialState, string> = {
  valid: "Valid",
  revoked: "Revoked on chain",
  expired: "Expired",
  "not yet valid": "Not yet valid",
  "issuer inactive": "Issuer not active",
  invalid: "Invalid for this deployment",
};

// an icon always comes with text, so colour is never the only signal
const ICONS: Record<string, string> = { valid: "✓", revoked: "✗", warn: "!", neutral: "•" };

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

// the backend sends chicago time as an iso string; it is only reformatted, so browser time never comes into it
function timeOnly(iso: string): string {
  const [hour, minute, second] = iso.slice(11, 19).split(":").map(Number);
  return `${((hour + 11) % 12) + 1}:${String(minute).padStart(2, "0")}:${String(second).padStart(2, "0")} ${hour < 12 ? "AM" : "PM"}`;
}

function zoneName(iso: string): string {
  const offset = iso.slice(19);
  return offset === "-06:00" ? "CST" : offset === "-05:00" ? "CDT" : `UTC${offset}`;
}

function humanClock(c: LabClock): string {
  const [year, month, day] = c.now.slice(0, 10).split("-").map(Number);
  return `${c.weekday.slice(0, 3)}, ${MONTHS[month - 1]} ${day}, ${year}, ${timeOnly(c.now)} ${zoneName(c.now)}`;
}

const shortAddress = (address: string) => `${address.slice(0, 6)}…${address.slice(-4)}`;
function newWallets(): Map<string, StudentWallet> {
  return new Map(STUDENTS.map((s) => [s.testId, new StudentWallet(s.testId)]));
}

export default function App({ visible = true, pollMs = 3000 }: { visible?: boolean; pollMs?: number }) {
  // wallets are made once per page load and live in memory only, a reload makes new keys
  const [wallets] = useState(newWallets);
  const [studentId, setStudentId] = useState<string>(STUDENTS[0].testId);
  const [labId, setLabId] = useState<string>(LABS[0]);
  const [deployment, setDeployment] = useState<Deployment | null>(null);
  const [deploymentError, setDeploymentError] = useState<string | null>(null);
  const [door, setDoor] = useState<DoorState>({ kind: "idle" });
  const [notice, setNotice] = useState<string | null>(null);
  const [status, setStatus] = useState<StatusView>(CHECKING);
  const [pageVisible, setPageVisible] = useState(() => document.visibilityState !== "hidden");
  const [, setVersion] = useState(0);
  // each tap gets a number, so an answer that arrives after the screen moved on is dropped
  const tapNumber = useRef(0);
  // each student, wallet, credential or lab change starts a new status generation; older answers are dropped
  const statusGen = useRef(0);
  const polling = useRef(false);
  const pollAgain = useRef(false);
  const active = visible && pageVisible;
  const activeRef = useRef(active);
  const current = useRef({ wallets, studentId, labId });
  current.current = { wallets, studentId, labId };
  activeRef.current = active;
  const wallet = wallets.get(studentId)!;
  const student = STUDENTS.find((s) => s.testId === studentId)!;
  const checking = door.kind === "checking";

  useEffect(() => {
    fetchDeployment()
      .then(setDeployment)
      .catch((error: Error) => setDeploymentError(error.message));
  }, []);

  const poll = useCallback(async () => {
    // one request at a time; a change while one is out asks for a fresh one after it
    if (polling.current) {
      pollAgain.current = true;
      return;
    }
    polling.current = true;
    pollAgain.current = false;
    const generation = statusGen.current;
    const { wallets: all, studentId: id, labId: lab } = current.current;
    const documents = all.get(id)!.credentials;
    const kinds = documents.map((d) => d.primaryType);
    let result;
    try {
      result = await fetchDoorStatus(lab, documents);
    } finally {
      polling.current = false;
    }
    if (generation === statusGen.current) {
      if (result.kind === "ok") {
        const value = result.value;
        setStatus({
          phase: "ok",
          states: Object.fromEntries(kinds.map((kind, i) => [kind, value.credentials[i]])),
          permission: value.permission,
          hours: value.hours,
          clock: value,
          lastChecked: value.now,
          message: null,
        });
      } else {
        // a failed refresh never leaves an earlier valid or within-hours state on screen
        setStatus((s) => ({ ...CHECKING, phase: "unavailable", clock: result.clock, lastChecked: s.lastChecked, message: result.message }));
      }
    }
    if ((pollAgain.current || generation !== statusGen.current) && activeRef.current) void poll();
  }, []);

  // a new generation shows Checking straight away and asks again
  const restartStatus = useCallback(() => {
    statusGen.current += 1;
    setStatus(CHECKING);
    if (activeRef.current) void poll();
  }, [poll]);

  useEffect(() => {
    const onChange = () => setPageVisible(document.visibilityState !== "hidden");
    document.addEventListener("visibilitychange", onChange);
    return () => document.removeEventListener("visibilitychange", onChange);
  }, []);

  // polls only while the door view and the browser tab are both visible; on return nothing shown
  // from before the pause counts until a fresh answer arrives
  useEffect(() => {
    if (!active) return;
    restartStatus();
    const timer = setInterval(() => void poll(), pollMs);
    return () => clearInterval(timer);
  }, [active, pollMs, poll, restartStatus]);

  useEffect(() => () => {
    // after unmount no answer may set state
    statusGen.current += 1;
  }, []);

  function moveOn() {
    tapNumber.current += 1;
    setDoor({ kind: "idle" });
  }

  async function importFiles(event: ChangeEvent<HTMLInputElement>) {
    const files = [...(event.target.files ?? [])];
    event.target.value = "";
    if (!deployment) return;
    const messages: string[] = [];
    let imported = false;
    for (const file of files) {
      try {
        const kind = wallet.importCredential(JSON.parse(await file.text()), deployment);
        messages.push(`${KINDS[kind]} credential imported`);
        imported = true;
      } catch (error) {
        const reason = error instanceof ImportError ? error.message : "the file is not valid JSON";
        messages.push(`${file.name}: ${reason}`);
      }
    }
    setNotice(messages.join(". "));
    setVersion((v) => v + 1);
    if (imported) restartStatus();
  }

  async function copyAddress() {
    try {
      await navigator.clipboard.writeText(wallet.address);
      setNotice(`Address copied for ${student.name}.`);
    } catch {
      setNotice("Copy failed, select the address text and copy it instead.");
    }
  }

  function resetWallet() {
    wallets.set(studentId, new StudentWallet(studentId));
    setNotice("New wallet created. Issue its three credentials again.");
    moveOn();
    setVersion((v) => v + 1);
    restartStatus();
  }

  async function simulateTap() {
    if (!deployment) return;
    const mine = ++tapNumber.current;
    const target = { testId: studentId, labId };
    setDoor({ kind: "checking" });
    try {
      const result = await tap(wallet, labId, deployment);
      if (mine === tapNumber.current) setDoor({ kind: "result", result, ...target });
    } catch (error) {
      // no usable answer is never an unlock
      if (mine === tapNumber.current) setDoor({ kind: "error", message: (error as Error).message, ...target });
    }
  }

  function credentialState(kind: CredentialKind): { text: string; tone: string } {
    if (status.phase === "unavailable") return { text: "Status unavailable", tone: "neutral" };
    const state = status.phase === "ok" ? status.states[kind] : undefined;
    if (state === undefined) return { text: "Checking status...", tone: "neutral" };
    return { text: STATE_LABELS[state], tone: state === "valid" ? "valid" : state === "revoked" ? "revoked" : "warn" };
  }

  function hoursText(): { text: string; tone: string } {
    if (status.phase === "unavailable") return { text: "Status unavailable", tone: "neutral" };
    if (status.phase === "checking" || status.hours === null) return { text: "Checking status...", tone: "neutral" };
    switch (status.hours.status) {
      case "within": return { text: "Within hours", tone: "valid" };
      case "outside": return { text: "Outside allowed hours", tone: "revoked" };
      case "no schedule": return { text: "No schedule", tone: "warn" };
      default: return { text: "Import a lab permission to see its hours", tone: "neutral" };
    }
  }

  function scheduleText(): string {
    const schedule = status.phase === "ok" ? status.hours?.schedule : null;
    if (!schedule) return status.phase === "ok" && status.hours?.status === "no schedule" ? "No schedule on chain for this lab and role" : "-";
    // only a stored schedule of every day from 00:00 to the end of the day is called open 24/7
    if (schedule.days.length === 7 && schedule.open === "00:00" && schedule.close === "24:00") return "Open 24/7";
    const days = schedule.days.map((d) => d.slice(0, 3)).join(", ");
    return schedule.open_today ? `Open today ${schedule.open}–${schedule.close} (${days})` : `Closed today (open ${days}, ${schedule.open}–${schedule.close})`;
  }

  const unlocked = door.kind === "result" && door.result.decision === "allow";
  const forWhom = (testId: string, lab: string) => `${STUDENTS.find((s) => s.testId === testId)?.name} (${testId}) at ${lab}`;
  const hours = hoursText();
  const permission = status.phase === "ok" ? status.permission : null;
  const doorTone = unlocked ? "open" : door.kind === "result" || door.kind === "error" ? "closed" : door.kind;

  return (
    <main className="page">
      {deploymentError && (
        <p className="banner" role="alert">
          Backend or chain unavailable ({deploymentError}). Start the node, deploy, and start the backend.
        </p>
      )}

      <section className="setup" aria-label="demo setup">
        <label>
          Student
          <select value={studentId} disabled={checking} onChange={(e) => { setStudentId(e.target.value); moveOn(); setNotice(null); restartStatus(); }}>
            {STUDENTS.map((s) => (
              <option key={s.testId} value={s.testId}>{s.name} ({s.testId})</option>
            ))}
          </select>
        </label>
        <label>
          Lab
          <select value={labId} disabled={checking} onChange={(e) => { setLabId(e.target.value); moveOn(); restartStatus(); }}>
            {LABS.map((lab) => <option key={lab} value={lab}>{LAB_LABELS[lab] ?? lab}</option>)}
          </select>
        </label>
        <div className="clock" aria-label="lab clock">
          <span className="field-label">Chicago time, from the backend</span>
          <strong>{status.clock ? humanClock(status.clock) : status.phase === "unavailable" ? "Unavailable" : "Checking..."}</strong>
        </div>
      </section>

      <div className="workspace">
        <section className="panel" aria-labelledby="credentials-heading">
          <div className="panel-head">
            <h2 id="credentials-heading">Credentials</h2>
            <span className="muted">{student.name} · {student.testId}</span>
          </div>

          <ul className="creds" aria-label="credential status">
            {ORDER.map((kind) => {
              const imported = wallet.has(kind);
              const state = credentialState(kind);
              return (
                <li key={kind} data-kind={kind} className={imported ? state.tone : "missing"}>
                  <span className="cred-name">
                    {ROW_LABELS[kind]}
                    <span className="cred-import">{imported ? "Imported" : "Not imported"}</span>
                  </span>
                  {imported && (
                    <span className="state">
                      <span className="icon" aria-hidden="true">{ICONS[state.tone]}</span>
                      <span>{state.text}</span>
                    </span>
                  )}
                </li>
              );
            })}
          </ul>
          <p className="quiet" aria-label="last status check">
            {status.lastChecked ? `Last checked ${timeOnly(status.lastChecked)}` : "Not checked yet"}
            {status.phase === "unavailable" && ` · status unavailable (${status.message})`}
          </p>

          <div className="actions">
            <label className={`button file-button${!deployment || checking ? " disabled" : ""}`}>
              Import credentials
              <input
                className="visually-hidden"
                type="file"
                accept=".json,application/json"
                multiple
                onChange={importFiles}
                disabled={!deployment || checking}
              />
            </label>
            <span className="hint">Import all three credentials.</span>
          </div>
          {notice && <p className="notice" role="status">{notice}</p>}

          <div className="wallet">
            <span className="field-label">Wallet</span>
            <code className="mono" title={wallet.address}>{shortAddress(wallet.address)}</code>
            <button type="button" className="small secondary" aria-label="Copy address" onClick={copyAddress}>Copy</button>
          </div>
          <p className="hint">Reloading creates a new wallet.</p>
          <details>
            <summary>Full wallet address</summary>
            <code className="mono block" aria-label="wallet address">{wallet.address}</code>
          </details>
          <details>
            <summary>Wallet settings</summary>
            <p className="hint">Reset makes a new wallet with a new address. Its credentials must be issued again.</p>
            <button type="button" className="secondary" onClick={resetWallet} disabled={checking}>Reset wallet</button>
          </details>
        </section>

        <section className="panel" aria-labelledby="door-heading">
          <h2 id="door-heading">Door station</h2>
          <dl className="schedule" aria-label="lab hours">
            <div><dt>Role</dt><dd>{permission ? permission.role : wallet.has("LabPermissionCredential") ? "-" : "No lab permission imported"}</dd></div>
            <div><dt>Today</dt><dd>{scheduleText()}</dd></div>
            <div>
              <dt>Hours</dt>
              <dd className={`hours ${hours.tone}`}>
                <span className="icon" aria-hidden="true">{ICONS[hours.tone]}</span>
                <span>{hours.text}</span>
              </dd>
            </div>
          </dl>
          {permission && !permission.matches_lab && (
            <p className="alert warn">Lab permission is for {permission.lab_id}, not {labId}, so the door will refuse it.</p>
          )}
          {status.phase === "unavailable" && (
            <p className="alert">Credential and hours status unavailable ({status.message}). Nothing above is current until the backend answers.</p>
          )}

          <button type="button" className="tap" onClick={simulateTap} disabled={!deployment || checking}>
            Simulate BearCard Tap
          </button>
          <p className="hint center">Final access is checked when you tap. Being within hours alone does not open the door.</p>

          <div className={`result ${doorTone}`}>
            <span className="field-label">Last tap result</span>
            <div className="result-main" role="status" aria-label="door">
              <span className="icon" aria-hidden="true">{unlocked ? "✓" : door.kind === "result" || door.kind === "error" ? "✗" : "•"}</span>
              {door.kind === "idle" && <span>Waiting for a tap</span>}
              {checking && <span>Checking access</span>}
              {door.kind === "result" && <span>{unlocked ? "Unlocked" : "Access denied"}</span>}
              {door.kind === "error" && <span>Access denied</span>}
            </div>
            {door.kind === "result" && (
              <>
                <p className="reason">{door.result.reason}</p>
                <p className="context">{forWhom(door.testId, door.labId)}</p>
                <dl className="meta">
                  {door.result.attempt_id !== undefined && (<div><dt>Attempt</dt><dd>#{door.result.attempt_id}</dd></div>)}
                  <div><dt>Audit</dt><dd>{door.result.audit ?? "not recorded"}</dd></div>
                </dl>
                <details>
                  <summary>Technical details</summary>
                  <dl className="details">
                    <dt>Test ID</dt><dd>{door.testId}</dd>
                    <dt>Lab</dt><dd>{door.labId}</dd>
                    <dt>Wallet</dt><dd className="mono">{wallets.get(door.testId)?.address ?? "-"}</dd>
                    <dt>Audit hash</dt><dd>{door.result.audit === "confirmed" ? "written on chain; compare hashes with Check audit in the Staff Portal" : "not confirmed on chain"}</dd>
                  </dl>
                </details>
              </>
            )}
            {door.kind === "error" && (
              <>
                <p className="reason">{door.message}, so the door stays locked.</p>
                <p className="context">{forWhom(door.testId, door.labId)}</p>
              </>
            )}
          </div>
        </section>
      </div>
    </main>
  );
}