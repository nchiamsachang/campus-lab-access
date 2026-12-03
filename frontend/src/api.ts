import { API_BASE } from "./config";
import type { Credential, Deployment, StudentWallet } from "./wallet";

export interface TapResult {
  decision: "allow" | "deny";
  reason: string;
  attempt_id?: number;
  audit?: string;
}

export class ApiError extends Error {}

async function call(base: string, path: string, init?: RequestInit): Promise<{ ok: boolean; status: number; body: any }> {
  let response: Response;
  try {
    response = await fetch(base + path, { ...init, headers: { "content-type": "application/json" } });
  } catch {
    throw new ApiError("the backend is not reachable");
  }
  const body = await response.json().catch(() => null);
  // the dev server answers 502 with no body when the backend is down
  if (body === null && [502, 503, 504].includes(response.status)) {
    throw new ApiError("the backend is not reachable");
  }
  return { ok: response.ok, status: response.status, body };
}

/** the deployment's signing domain and type definitions, checked against the contract by the backend. */
export async function fetchDeployment(base = API_BASE): Promise<Deployment> {
  const { ok, status, body } = await call(base, "/deployment");
  if (!ok || !body?.domain || !body?.credential_types || !body?.type_ids || !body?.door_challenge_types) {
    throw new ApiError(body?.detail ?? `the backend answered ${status}`);
  }
  return {
    domain: body.domain,
    credentialTypes: body.credential_types,
    typeIds: body.type_ids,
    doorChallengeTypes: body.door_challenge_types,
  };
}

/** a well-formed access answer, or an error. only a 200 with decision allow can ever unlock. */
function accessAnswer(ok: boolean, status: number, body: any): TapResult {
  const wellFormed = body && (body.decision === "allow" || body.decision === "deny") && typeof body.reason === "string";
  if (!wellFormed) throw new ApiError(`the backend gave no usable answer (${status})`);
  if (!ok && body.decision === "allow") throw new ApiError(`the backend answered ${status}`);
  return body as TapResult;
}

export interface StaffUser {
  username: string;
  role: string;
  issuer_type: string | null;
}

// unreadable is only made here, for an outcome the backend never sends
export type Outcome = "unlocked" | "denied" | "unknown" | "unverified" | "inconsistent" | "unreadable";

export interface Attempt {
  id: number;
  attempted_at: string;
  lab_id: string | null;
  student_id: string | null;
  wallet: string | null;
  decision: string;
  reason: string;
  audit_status: string;
  verdict: string;
  outcome: Outcome;
  door_opened: boolean | null;
}

export interface AttemptLog {
  chain_checked: boolean;
  attempts: Attempt[];
}

export interface AuditCheck {
  attempt_id: number;
  verdict: string;
  audit_status: string;
  outcome: Outcome;
  door_opened: boolean | null;
  note: string | null;
  recomputed_hash: string | null;
  stored_hash: string | null;
  on_chain_hash: string | null;
}

export type Failure = {
  kind: "signed-out" | "forbidden" | "not-found" | "unavailable" | "failed";
  message: string;
};
export type StaffResult<T> = { kind: "ok"; value: T } | Failure;

const OUTCOMES: readonly string[] = ["unlocked", "denied", "unknown", "unverified", "inconsistent"];

/** the door state from the outcome fields only, where unlocked needs door_opened true and anything unrecognized is unreadable. */
function doorState(outcome: unknown, doorOpened: unknown): { outcome: Outcome; door_opened: boolean | null } {
  const unknown = { outcome: "unreadable" as const, door_opened: null };
  if (typeof outcome !== "string" || !OUTCOMES.includes(outcome)) return unknown;
  const flag = typeof doorOpened === "boolean" ? doorOpened : null;
  // an unlock needs door_opened true, and no other outcome may claim the door opened
  if (outcome === "unlocked" ? flag !== true : flag === true) return unknown;
  return { outcome: outcome as Outcome, door_opened: flag };
}

const text = (value: unknown): value is string => typeof value === "string";
const textOrNull = (value: unknown): value is string | null => value === null || typeof value === "string";

function parseAttempt(row: any): Attempt | null {
  if (!row || typeof row.id !== "number" || !text(row.attempted_at) || !text(row.decision) || !text(row.reason)) return null;
  if (!text(row.audit_status) || !text(row.verdict)) return null;
  if (!textOrNull(row.lab_id) || !textOrNull(row.student_id) || !textOrNull(row.wallet)) return null;
  return {
    id: row.id,
    attempted_at: row.attempted_at,
    lab_id: row.lab_id,
    student_id: row.student_id,
    wallet: row.wallet,
    decision: row.decision,
    reason: row.reason,
    audit_status: row.audit_status,
    verdict: row.verdict,
    ...doorState(row.outcome, row.door_opened),
  };
}

function parseAuditCheck(body: any): AuditCheck | null {
  if (!body || typeof body.attempt_id !== "number" || !text(body.verdict) || !text(body.audit_status)) return null;
  const hashes = [body.recomputed_hash, body.stored_hash, body.on_chain_hash];
  if (!textOrNull(body.note) || !hashes.every(textOrNull)) return null;
  return {
    attempt_id: body.attempt_id,
    verdict: body.verdict,
    audit_status: body.audit_status,
    note: body.note,
    recomputed_hash: body.recomputed_hash,
    stored_hash: body.stored_hash,
    on_chain_hash: body.on_chain_hash,
    ...doorState(body.outcome, body.door_opened),
  };
}

/** one staff request that tells signed out, forbidden, missing and unreachable apart and treats an answer it cannot read as an error. */
async function staffCall<T>(
  path: string,
  init: RequestInit | undefined,
  parse: (body: any) => T | null,
  base: string,
  messages: { forbidden?: string; notFound?: string } = {},
): Promise<StaffResult<T>> {
  let answer: Awaited<ReturnType<typeof call>>;
  try {
    answer = await call(base, path, init);
  } catch (error) {
    return { kind: "unavailable", message: (error as Error).message };
  }
  const { ok, status, body } = answer;
  const detail = typeof body?.detail === "string" ? body.detail : `the backend answered ${status}`;
  if (status === 401) return { kind: "signed-out", message: detail };
  if (status === 403) return { kind: "forbidden", message: messages.forbidden ?? detail };
  if (status === 404) return { kind: "not-found", message: messages.notFound ?? detail };
  if (status === 502 || status === 503 || status === 504) return { kind: "unavailable", message: detail };
  if (!ok) return { kind: "failed", message: detail };
  const value = parse(body);
  if (value === null) return { kind: "failed", message: `the backend gave no usable answer (${status})` };
  return { kind: "ok", value };
}

const parseStaffUser = (body: any): StaffUser | null =>
  body && text(body.username) && text(body.role) && textOrNull(body.issuer_type ?? null)
    ? { username: body.username, role: body.role, issuer_type: body.issuer_type ?? null }
    : null;

/** the password goes to /auth/login only. */
export const login = (username: string, password: string, base = API_BASE) =>
  staffCall("/auth/login", { method: "POST", body: JSON.stringify({ username, password }) }, parseStaffUser, base);

export const logout = (base = API_BASE) => staffCall("/auth/logout", { method: "POST" }, () => true as const, base);

export const me = (base = API_BASE) => staffCall("/auth/me", undefined, parseStaffUser, base);

export const fetchAttempts = (limit = 50, base = API_BASE) =>
  staffCall(
    `/staff/attempts?limit=${limit}`,
    undefined,
    (body): AttemptLog | null => {
      if (!body || typeof body.chain_checked !== "boolean" || !Array.isArray(body.attempts)) return null;
      const attempts = body.attempts.map(parseAttempt);
      return attempts.every((a: Attempt | null) => a !== null) ? { chain_checked: body.chain_checked, attempts } : null;
    },
    base,
  );

export const fetchAuditCheck = (attemptId: number, base = API_BASE) =>
  staffCall(`/admin/audit/${attemptId}`, undefined, parseAuditCheck, base, { forbidden: "admins only", notFound: "no such attempt" });

export type CredentialState = "valid" | "revoked" | "expired" | "not yet valid" | "issuer inactive" | "invalid";
export type HoursState = "within" | "outside" | "no schedule" | "no permission";

export interface LabClock {
  now: string;
  timezone: string;
  weekday: string;
}

export interface DoorStatus extends LabClock {
  lab_id: string;
  credentials: CredentialState[];
  permission: { lab_id: string; role: string; matches_lab: boolean } | null;
  hours: { status: HoursState; schedule: { days: string[]; open: string; close: string; open_today: boolean } | null };
}

export type DoorStatusResult = { kind: "ok"; value: DoorStatus } | { kind: "unavailable"; message: string; clock: LabClock | null };

const CREDENTIAL_STATES: readonly string[] = ["valid", "revoked", "expired", "not yet valid", "issuer inactive", "invalid"];
const HOURS_STATES: readonly string[] = ["within", "outside", "no schedule", "no permission"];

function parseClock(body: any): LabClock | null {
  return body && text(body.now) && text(body.timezone) && text(body.weekday) ? { now: body.now, timezone: body.timezone, weekday: body.weekday } : null;
}

function parseDoorStatus(body: any, sent: number): DoorStatus | null {
  const clock = parseClock(body);
  if (!clock || !text(body.lab_id) || !Array.isArray(body.credentials) || body.credentials.length !== sent) return null;
  const states = body.credentials.map((c: any) => (c && CREDENTIAL_STATES.includes(c.status) ? (c.status as CredentialState) : null));
  if (states.some((s: CredentialState | null) => s === null)) return null;
  const p = body.permission;
  if (p !== null && !(p && text(p.lab_id) && text(p.role) && typeof p.matches_lab === "boolean")) return null;
  const h = body.hours;
  if (!h || !HOURS_STATES.includes(h.status)) return null;
  const s = h.schedule;
  if (s !== null && !(s && Array.isArray(s.days) && s.days.every(text) && text(s.open) && text(s.close) && typeof s.open_today === "boolean")) return null;
  // a within-hours answer must come with the schedule it was read from
  if (h.status === "within" && s === null) return null;
  return {
    ...clock,
    lab_id: body.lab_id,
    credentials: states,
    permission: p === null ? null : { lab_id: p.lab_id, role: p.role, matches_lab: p.matches_lab },
    hours: { status: h.status, schedule: s === null ? null : { days: s.days, open: s.open, close: s.close, open_today: s.open_today } },
  };
}

/** read-only status for the door page: never makes a challenge, an attempt or a transaction. */
export async function fetchDoorStatus(labId: string, credentials: Credential[], base = API_BASE): Promise<DoorStatusResult> {
  let answer: Awaited<ReturnType<typeof call>>;
  try {
    answer = await call(base, "/door/status", { method: "POST", body: JSON.stringify({ lab_id: labId, credentials }) });
  } catch (error) {
    return { kind: "unavailable", message: (error as Error).message, clock: null };
  }
  const { ok, status, body } = answer;
  if (!ok) {
    const message = typeof body?.detail === "string" ? body.detail : `the backend answered ${status}`;
    return { kind: "unavailable", message, clock: parseClock(body) };
  }
  const value = parseDoorStatus(body, credentials.length);
  return value ? { kind: "ok", value } : { kind: "unavailable", message: "the backend gave no usable status", clock: null };
}

/** one simulated bearcard tap: a fresh challenge, the wallet's signature, then the access check. */
export async function tap(wallet: StudentWallet, labId: string, deployment: Deployment, base = API_BASE): Promise<TapResult> {
  const challenge = await call(base, "/challenges", { method: "POST", body: JSON.stringify({ lab_id: labId }) });
  if (!challenge.ok || typeof challenge.body?.nonce !== "string") {
    throw new ApiError(`no challenge from the backend (${challenge.status})`);
  }
  const nonce: string = challenge.body.nonce;
  const signature = await wallet.signDoorChallenge(deployment, nonce, labId);
  const { ok, status, body } = await call(base, "/access/check", {
    method: "POST",
    body: JSON.stringify({
      lab_id: labId,
      student_id: wallet.testId,
      holder: wallet.address,
      nonce,
      signature,
      credentials: wallet.credentials,
    }),
  });
  return accessAnswer(ok, status, body);
}
