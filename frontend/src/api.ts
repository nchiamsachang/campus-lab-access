import { API_BASE } from "./config";
import type { Deployment, StudentWallet } from "./wallet";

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
