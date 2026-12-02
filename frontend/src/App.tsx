import { useEffect, useRef, useState, type ChangeEvent } from "react";

import { fetchDeployment, tap, type TapResult } from "./api";
import { LABS, STUDENTS } from "./config";
import { ImportError, KINDS, StudentWallet, type CredentialKind, type Deployment } from "./wallet";

type DoorState =
  | { kind: "idle" }
  | { kind: "checking" }
  | { kind: "result"; result: TapResult; testId: string; labId: string }
  | { kind: "error"; message: string; testId: string; labId: string };

function newWallets(): Map<string, StudentWallet> {
  return new Map(STUDENTS.map((s) => [s.testId, new StudentWallet(s.testId)]));
}

export default function App() {
  // wallets are made once per page load and live in memory only, a reload makes new keys
  const [wallets] = useState(newWallets);
  const [studentId, setStudentId] = useState<string>(STUDENTS[0].testId);
  const [labId, setLabId] = useState<string>(LABS[0]);
  const [deployment, setDeployment] = useState<Deployment | null>(null);
  const [deploymentError, setDeploymentError] = useState<string | null>(null);
  const [door, setDoor] = useState<DoorState>({ kind: "idle" });
  const [notice, setNotice] = useState<string | null>(null);
  const [, setVersion] = useState(0);
  // each tap gets a number, so an answer that arrives after the screen moved on is dropped
  const tapNumber = useRef(0);
  const wallet = wallets.get(studentId)!;
  const student = STUDENTS.find((s) => s.testId === studentId)!;
  const checking = door.kind === "checking";

  useEffect(() => {
    fetchDeployment()
      .then(setDeployment)
      .catch((error: Error) => setDeploymentError(error.message));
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
    for (const file of files) {
      try {
        const kind = wallet.importCredential(JSON.parse(await file.text()), deployment);
        messages.push(`${KINDS[kind]} credential imported`);
      } catch (error) {
        const reason = error instanceof ImportError ? error.message : "the file is not valid JSON";
        messages.push(`${file.name}: ${reason}`);
      }
    }
    setNotice(messages.join(". "));
    setVersion((v) => v + 1);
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

  const unlocked = door.kind === "result" && door.result.decision === "allow";
  const forWhom = (testId: string, lab: string) => `${STUDENTS.find((s) => s.testId === testId)?.name} (${testId}) at ${lab}`;

  return (
    <main className="layout">
      <header>
        <h1>Campus Lab Access</h1>
        <p className="sub">Simulated door, fictional students, local test chain</p>
      </header>

      {deploymentError && (
        <p className="banner" role="alert">
          Backend or chain unavailable ({deploymentError}). Start the node, deploy, and start the backend.
        </p>
      )}

      <section className="panel">
        <h2>Student and wallet</h2>
        <label>
          Fictional student
          <select value={studentId} disabled={checking} onChange={(e) => { setStudentId(e.target.value); moveOn(); setNotice(null); }}>
            {STUDENTS.map((s) => (
              <option key={s.testId} value={s.testId}>{s.name} ({s.testId})</option>
            ))}
          </select>
        </label>
        <p className="mono" aria-label="wallet address">Wallet {wallet.address}</p>
        <button type="button" onClick={copyAddress}>Copy address</button>
        <ul className="creds">
          {(Object.keys(KINDS) as CredentialKind[]).map((kind) => (
            <li key={kind} className={wallet.has(kind) ? "ok" : "missing"}>
              {KINDS[kind]}: {wallet.has(kind) ? "imported (issuer checked at the door)" : "missing"}
            </li>
          ))}
        </ul>
        <label className="file">
          Import credential files
          <input type="file" accept=".json,application/json" multiple onChange={importFiles} disabled={!deployment || checking} />
        </label>
        <button type="button" className="secondary" onClick={resetWallet} disabled={checking}>Reset wallet</button>
        {notice && <p className="notice" role="status">{notice}</p>}
        <p className="hint">
          Keys exist only in this page's memory. Issue credentials to the address above with the issuer tool
          (--student-id {student.testId}), then import the files.
        </p>
      </section>

      <section className="panel">
        <h2>Door station</h2>
        <label>
          Lab
          <select value={labId} disabled={checking} onChange={(e) => { setLabId(e.target.value); moveOn(); }}>
            {LABS.map((lab) => <option key={lab} value={lab}>{lab}</option>)}
          </select>
        </label>
        <button type="button" className="tap" onClick={simulateTap} disabled={!deployment || checking}>
          Simulate BearCard Tap
        </button>
        <div className={`door ${unlocked ? "open" : door.kind === "idle" || checking ? "idle" : "closed"}`} role="status" aria-label="door">
          {door.kind === "idle" && "Waiting for a tap"}
          {checking && "Checking..."}
          {door.kind === "result" && (unlocked ? "Unlocked" : "Access denied")}
          {door.kind === "error" && "Access denied"}
        </div>
        {door.kind === "result" && (
          <dl className="details">
            <dt>For</dt><dd>{forWhom(door.testId, door.labId)}</dd>
            <dt>Reason</dt><dd>{door.result.reason}</dd>
            <dt>Audit hash</dt><dd>{door.result.audit ?? "not recorded"}</dd>
            {door.result.attempt_id !== undefined && (<><dt>Attempt</dt><dd>#{door.result.attempt_id}</dd></>)}
          </dl>
        )}
        {door.kind === "error" && (
          <p className="details">For {forWhom(door.testId, door.labId)}: {door.message}, so the door stays locked.</p>
        )}
        <p className="hint">
          The tap only supplies the test ID. Entry needs the wallet's signature over a fresh challenge and
          three valid credentials, checked by the backend and the chain.
        </p>
      </section>
    </main>
  );
}
