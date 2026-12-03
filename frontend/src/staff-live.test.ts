import { readFileSync } from "node:fs";

import { afterAll, beforeAll, describe, expect, it } from "vitest";

import { fetchAttempts, fetchAuditCheck, login, logout, me, type Attempt } from "./api";

// runs only from the live harness, after its taps, with throwaway staff accounts it created
const LIVE = process.env.LIVE_DEMO_DIR;
const MARK = Number(process.env.LIVE_ATTEMPT_MARK);
const BASE = "http://127.0.0.1:8000";

type Jar = Map<string, string>;
let jar: Jar = new Map();
const realFetch = globalThis.fetch;

// node fetch keeps no cookies, so this stands in for the browser's cookie store
async function fetchWithJar(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  const headers = new Headers(init?.headers);
  if (jar.size) headers.set("cookie", [...jar].map(([k, v]) => `${k}=${v}`).join("; "));
  const response = await realFetch(input, { ...init, headers });
  for (const line of response.headers.getSetCookie()) {
    const [pair, ...attributes] = line.split(";");
    const [name, value] = [pair.slice(0, pair.indexOf("=")).trim(), pair.slice(pair.indexOf("=") + 1).trim().replace(/^"|"$/g, "")];
    const expired = !value || attributes.some((a) => /^\s*max-age=0\s*$/i.test(a));
    if (expired) jar.delete(name);
    else jar.set(name, value);
  }
  return response;
}

async function as<T>(which: Jar, run: () => Promise<T>): Promise<T> {
  jar = which;
  return run();
}

describe.skipIf(!LIVE || !Number.isInteger(MARK))("live staff portal check through the real backend", () => {
  const staff = LIVE ? JSON.parse(readFileSync(`${LIVE}/staff.json`, "utf8")) : null;
  const adminJar: Jar = new Map();
  const issuerJar: Jar = new Map();
  const ours = (attempts: Attempt[]) => attempts.filter((a) => a.id > MARK);

  beforeAll(() => {
    globalThis.fetch = fetchWithJar as typeof fetch;
  });
  afterAll(() => {
    globalThis.fetch = realFetch;
  });

  it("refuses every staff route without a session", async () => {
    const none: Jar = new Map();
    expect((await as(none, () => me(BASE))).kind).toBe("signed-out");
    expect((await as(none, () => fetchAttempts(50, BASE))).kind).toBe("signed-out");
    expect((await as(none, () => fetchAuditCheck(1, BASE))).kind).toBe("signed-out");
    const wrong = await as(none, () => login(staff.issuer.username, staff.issuer.password + "x", BASE));
    expect(wrong).toEqual({ kind: "signed-out", message: "invalid username or password" });
    expect(none.size).toBe(0);
  });

  it("shows an issuer the history with checked outcomes and refuses the admin audit routes", async () => {
    const signedIn = await as(issuerJar, () => login(staff.issuer.username, staff.issuer.password, BASE));
    expect(signedIn).toMatchObject({ kind: "ok", value: { username: staff.issuer.username, role: "issuer" } });
    expect(issuerJar.has("staff_session")).toBe(true);

    const result = await as(issuerJar, () => fetchAttempts(200, BASE));
    if (result.kind !== "ok") throw new Error(`history failed: ${result.message}`);
    expect(result.value.chain_checked).toBe(true);
    const rows = ours(result.value.attempts);
    // lab-101, wrong lab, closed lab, open lab, open lab with the lab-101 permission, then two after the revocation
    expect(rows).toHaveLength(7);
    const unlocked = rows.filter((r) => r.outcome === "unlocked");
    const denied = rows.filter((r) => r.outcome === "denied");
    expect(unlocked.length + denied.length).toBe(7);
    // the open lab unlocks at any hour
    expect(unlocked.filter((r) => r.lab_id === "lab-open-demo")).toHaveLength(1);
    const lab101 = unlocked.filter((r) => r.lab_id === "lab-101");
    if (lab101.length === 1) {
      expect(lab101[0]).toMatchObject({ decision: "allow", audit_status: "confirmed", verdict: "intact", door_opened: true });
    } else {
      // after 22:00 chicago or on a sunday the lab-101 tap is denied for its hours instead
      expect(lab101).toHaveLength(0);
      expect(denied.some((r) => r.lab_id === "lab-101" && r.reason === "outside lab hours for the assistant role")).toBe(true);
    }
    expect(denied.some((r) => r.lab_id === "lab-closed-demo" && r.reason === "outside lab hours for the assistant role")).toBe(true);
    for (const row of denied) expect(row).toMatchObject({ decision: "deny", door_opened: false });
    expect(denied.some((r) => r.reason.includes("has been revoked"))).toBe(true);

    const single = await as(issuerJar, () => fetchAuditCheck(rows[0].id, BASE));
    expect(single).toEqual({ kind: "forbidden", message: "admins only" });
    const sweep = await as(issuerJar, () => fetchWithJar(`${BASE}/admin/audit`));
    expect(sweep.status).toBe(403);
    console.log(`live staff: issuer saw ${rows.length} attempts from this run, admin audit refused`);
  }, 60_000);

  it("gives an admin the audit check for one attempt", async () => {
    expect((await as(adminJar, () => login(staff.admin.username, staff.admin.password, BASE))).kind).toBe("ok");
    const history = await as(adminJar, () => fetchAttempts(200, BASE));
    if (history.kind !== "ok") throw new Error(`history failed: ${history.message}`);
    const rows = ours(history.value.attempts);
    const unlockedRow = rows.find((r) => r.outcome === "unlocked");
    const deniedId = rows.find((r) => r.outcome === "denied")!.id;

    const check = await as(adminJar, () => fetchAuditCheck(unlockedRow?.id ?? deniedId, BASE));
    if (check.kind !== "ok") throw new Error(`audit check failed: ${check.message}`);
    expect(check.value).toMatchObject({ verdict: "intact", audit_status: "confirmed", note: null });
    if (unlockedRow) expect(check.value).toMatchObject({ outcome: "unlocked", door_opened: true });
    expect(check.value.on_chain_hash).toBe(check.value.stored_hash);
    expect(check.value.recomputed_hash).toBe(check.value.stored_hash);

    const deniedCheck = await as(adminJar, () => fetchAuditCheck(deniedId, BASE));
    expect(deniedCheck).toMatchObject({ kind: "ok", value: { outcome: "denied", door_opened: false } });
    expect(await as(adminJar, () => fetchAuditCheck(2_000_000_000, BASE))).toEqual({ kind: "not-found", message: "no such attempt" });
    const sweep = await as(adminJar, () => fetchWithJar(`${BASE}/admin/audit`));
    expect(sweep.status).toBe(200);
  }, 60_000);

  it("ends both sessions on sign-out, and a replayed old cookie is refused", async () => {
    for (const [who, which] of [["admin", adminJar], ["issuer", issuerJar]] as const) {
      const oldCookie = which.get("staff_session");
      expect(oldCookie, who).toBeTruthy();
      expect((await as(which, () => logout(BASE))).kind).toBe("ok");
      expect(which.has("staff_session")).toBe(false);
      expect((await as(which, () => me(BASE))).kind).toBe("signed-out");
      // the server forgot the session, not just the cookie
      const replay: Jar = new Map([["staff_session", oldCookie!]]);
      expect((await as(replay, () => me(BASE))).kind).toBe("signed-out");
      expect((await as(replay, () => fetchAttempts(50, BASE))).kind).toBe("signed-out");
      expect((await as(replay, () => fetchAuditCheck(1, BASE))).kind).toBe("signed-out");
    }
  }, 60_000);
});
