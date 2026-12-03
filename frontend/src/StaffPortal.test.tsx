import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import StaffPortal from "./StaffPortal";

type Route = () => Response | Promise<Response>;

const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status });
const PASSWORD = "not-a-real-password";

const ISSUER = { username: "log_ivy", role: "issuer", issuer_type: "safety_training" };
const ADMIN = { username: "audit_ada", role: "admin", issuer_type: null };

function row(id: number, outcome: unknown, doorOpened: unknown, extra: object = {}) {
  return {
    id,
    attempted_at: `2027-01-06T17:0${id}:00+00:00`,
    lab_id: "lab-101",
    student_id: "TEST-0001",
    wallet: "0x" + "ab".repeat(20),
    identity_verified: true,
    decision: "allow",
    reason: `reason number ${id}`,
    audit_status: "confirmed",
    verdict: "intact",
    outcome,
    door_opened: doorOpened,
    ...extra,
  };
}

const log = (attempts: object[], chainChecked = true) => json(200, { chain_checked: chainChecked, attempts });

const CHECK = {
  attempt_id: 5,
  verdict: "intact",
  audit_status: "confirmed",
  outcome: "unlocked",
  door_opened: true,
  note: null,
  recomputed_hash: "0x" + "11".repeat(32),
  stored_hash: "0x" + "11".repeat(32),
  on_chain_hash: "0x" + "11".repeat(32),
};

// a stand-in backend keyed by "METHOD /path", the query string is ignored
function stubBackend(routes: Record<string, Route>) {
  const calls: { key: string; body: string }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const key = `${init?.method ?? "GET"} ${url.replace("/api", "").split("?")[0]}`;
    calls.push({ key, body: String(init?.body ?? "") });
    const route = routes[key];
    return route ? route() : json(404, { detail: "not found" });
  }));
  return calls;
}

async function signIn(password = PASSWORD) {
  fireEvent.change(await screen.findByLabelText("Username"), { target: { value: "someone" } });
  fireEvent.change(screen.getByLabelText("Password"), { target: { value: password } });
  fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
}

let writes: ReturnType<typeof vi.spyOn>;

beforeEach(() => {
  writes = vi.spyOn(Storage.prototype, "setItem");
});

afterEach(() => {
  // the staff screens never put anything in browser storage
  expect(writes).not.toHaveBeenCalled();
  writes.mockRestore();
  cleanup();
  vi.unstubAllGlobals();
});

describe("sign-in", () => {
  it("shows only the sign-in form when there is no session", async () => {
    stubBackend({ "GET /auth/me": () => json(401, { detail: "not signed in" }) });
    render(<StaffPortal />);
    expect(await screen.findByRole("button", { name: "Sign in" })).toBeTruthy();
    expect(screen.queryByText("Access history")).toBeNull();
    expect(screen.queryByRole("table")).toBeNull();
    expect(screen.queryByRole("button", { name: "Sign out" })).toBeNull();
  });

  it("shows the account and the log after a valid sign-in", async () => {
    stubBackend({
      "GET /auth/me": () => json(401, { detail: "not signed in" }),
      "POST /auth/login": () => json(200, ISSUER),
      "GET /staff/attempts": () => log([row(3, "unlocked", true)]),
    });
    render(<StaffPortal />);
    await signIn();
    expect(await screen.findByText("log_ivy")).toBeTruthy();
    expect(screen.getByText(/role issuer/)).toBeTruthy();
    expect(await screen.findByText("reason number 3")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Sign out" })).toBeTruthy();
  });

  it("shows the backend message and clears the password after a failed sign-in", async () => {
    const calls = stubBackend({
      "GET /auth/me": () => json(401, { detail: "not signed in" }),
      "POST /auth/login": () => json(401, { detail: "invalid username or password" }),
    });
    render(<StaffPortal />);
    await signIn();
    expect(await screen.findByText("invalid username or password")).toBeTruthy();
    expect((screen.getByLabelText("Password") as HTMLInputElement).value).toBe("");
    expect(screen.queryByRole("table")).toBeNull();
    expect(calls.some((c) => c.key === "GET /staff/attempts")).toBe(false);
  });

  it("clears the password after a successful sign-in and sends it only to the login route", async () => {
    const calls = stubBackend({
      "GET /auth/me": () => json(401, { detail: "not signed in" }),
      "POST /auth/login": () => json(200, ADMIN),
      "GET /staff/attempts": () => log([]),
      "GET /admin/audit/5": () => json(200, CHECK),
      "POST /auth/logout": () => new Response(null, { status: 204 }),
    });
    render(<StaffPortal />);
    await signIn();
    await screen.findByText("No attempts yet.");
    fireEvent.change(screen.getByLabelText("Attempt number"), { target: { value: "5" } });
    fireEvent.click(screen.getByRole("button", { name: "Check attempt" }));
    await screen.findByLabelText("audit check result");
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
    await screen.findByRole("button", { name: "Sign in" });
    expect((screen.getByLabelText("Password") as HTMLInputElement).value).toBe("");
    for (const call of calls) {
      expect(call.body.includes(PASSWORD)).toBe(call.key === "POST /auth/login");
    }
    expect(calls.filter((c) => c.body.includes(PASSWORD))).toHaveLength(1);
  });

  it("says the backend is unreachable instead of treating a bodyless 502 as signed out", async () => {
    stubBackend({ "GET /auth/me": () => new Response(null, { status: 502 }) });
    render(<StaffPortal />);
    expect(await screen.findByText("the backend is not reachable")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Sign in" })).toBeTruthy();
  });
});

describe("access history", () => {
  const signedIn = (attempts: Route, extra: Record<string, Route> = {}) =>
    stubBackend({ "GET /auth/me": () => json(200, ISSUER), "GET /staff/attempts": attempts, ...extra });

  it("gives every outcome its own label and never shows a decision as the door state", async () => {
    signedIn(() => log([
      // the raw decision is allow on every row, only the outcome says what the door did
      row(1, "unlocked", true),
      row(2, "denied", false, { decision: "deny" }),
      row(3, "unknown", null),
      row(4, "unverified", null, { verdict: "chain unavailable" }),
      row(5, "inconsistent", false, { verdict: "tampered" }),
    ]));
    render(<StaffPortal />);
    await screen.findByText("reason number 1");
    expect(screen.getAllByText("Unlocked")).toHaveLength(1);
    expect(screen.getByText("Denied")).toBeTruthy();
    expect(screen.getByText("Unknown (no final result saved)")).toBeTruthy();
    expect(screen.getByText("Unverified (chain could not be read)")).toBeTruthy();
    expect(screen.getByText("Inconsistent (saved unlock not supported by the audit)")).toBeTruthy();
    expect(screen.getAllByText("not known")).toHaveLength(2);
  });

  it.each([
    ["an unrecognized outcome", "granted", true],
    ["unlocked without door_opened", "unlocked", null],
    ["unlocked with door_opened false", "unlocked", false],
    ["unlocked with a non boolean door_opened", "unlocked", "yes"],
    ["a missing outcome", undefined, true],
  ])("never shows %s as Unlocked", async (_name, outcome, doorOpened) => {
    signedIn(() => log([row(1, outcome, doorOpened)]));
    render(<StaffPortal />);
    await screen.findByText("reason number 1");
    expect(screen.queryByText("Unlocked")).toBeNull();
    // an unreadable outcome is not claimed to mean that no result was saved
    expect(screen.getByText("Unknown")).toBeTruthy();
    expect(screen.queryByText("Unknown (no final result saved)")).toBeNull();
  });

  it("never shows a denied or inconsistent outcome that claims the door opened as opened", async () => {
    signedIn(() => log([row(1, "denied", true), row(2, "inconsistent", true)]));
    render(<StaffPortal />);
    await screen.findByText("reason number 1");
    expect(screen.queryByText("opened")).toBeNull();
    expect(screen.getAllByText("Unknown")).toHaveLength(2);
  });

  it("warns when the chain could not be read", async () => {
    signedIn(() => log([row(1, "unverified", null)], false));
    render(<StaffPortal />);
    expect(await screen.findByText(/chain could not be read, so no unlock below is verified/)).toBeTruthy();
  });

  it("shows no warning when the chain was read", async () => {
    signedIn(() => log([row(1, "unlocked", true)]));
    render(<StaffPortal />);
    await screen.findByText("reason number 1");
    expect(screen.queryByText(/no unlock below is verified/)).toBeNull();
  });

  it("treats a malformed log as an error and shows no rows", async () => {
    signedIn(() => json(200, { chain_checked: true, attempts: [{ id: 1 }] }));
    render(<StaffPortal />);
    expect(await screen.findByText(/no usable answer/)).toBeTruthy();
    expect(screen.queryByRole("table")).toBeNull();
  });

  it("clears the rows when a refresh fails but stays signed in", async () => {
    let fail = false;
    signedIn(() => (fail ? new Response(null, { status: 503 }) : log([row(1, "unlocked", true)])));
    render(<StaffPortal />);
    await screen.findByText("reason number 1");
    fail = true;
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    expect(await screen.findByText(/Could not load the history/)).toBeTruthy();
    expect(screen.queryByText("reason number 1")).toBeNull();
    expect(screen.getByRole("button", { name: "Sign out" })).toBeTruthy();
  });

  it.each([
    ["rows", () => log([row(7, "denied", false)]), "reason number 7"],
    ["an error", () => json(503, { detail: "database unavailable" }), "Could not load the history (database unavailable)."],
  ])("keeps the newer refresh when an older one answers last with %s first", async (_name, newer, shownText) => {
    const held: ((r: Response) => void)[] = [];
    let calls = 0;
    signedIn(() => {
      // the first load answers at once, the two refreshes are held
      if (++calls === 1) return log([]);
      return new Promise<Response>((resolve) => { held.push(resolve); });
    });
    render(<StaffPortal />);
    await screen.findByText("No attempts yet.");
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await waitFor(() => expect(held).toHaveLength(2));
    await act(async () => { held[1](newer()); });
    expect(await screen.findByText(shownText)).toBeTruthy();
    // the older refresh answers last and must not replace the newer result
    await act(async () => { held[0](log([row(9, "unlocked", true)])); });
    expect(screen.queryByText("reason number 9")).toBeNull();
    expect(screen.queryByText("Unlocked")).toBeNull();
    expect(screen.getByText(shownText)).toBeTruthy();
  });

  it("returns to sign-in and drops the data when a refresh gets a 401", async () => {
    let expired = false;
    signedIn(() => (expired ? json(401, { detail: "not signed in" }) : log([row(1, "unlocked", true)])));
    render(<StaffPortal />);
    await screen.findByText("reason number 1");
    expired = true;
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    expect(await screen.findByRole("button", { name: "Sign in" })).toBeTruthy();
    expect(screen.queryByText("reason number 1")).toBeNull();
    expect(screen.queryByText("log_ivy")).toBeNull();
  });
});

describe("sign-out", () => {
  it("calls the logout route and removes the staff data", async () => {
    const calls = stubBackend({
      "GET /auth/me": () => json(200, ISSUER),
      "GET /staff/attempts": () => log([row(1, "unlocked", true)]),
      "POST /auth/logout": () => new Response(null, { status: 204 }),
    });
    render(<StaffPortal />);
    await screen.findByText("reason number 1");
    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
    expect(await screen.findByRole("button", { name: "Sign in" })).toBeTruthy();
    expect(screen.queryByText("reason number 1")).toBeNull();
    expect(calls.filter((c) => c.key === "POST /auth/logout")).toHaveLength(1);
  });

  it("removes the staff data even when the logout call fails, and warns", async () => {
    stubBackend({
      "GET /auth/me": () => json(200, ISSUER),
      "GET /staff/attempts": () => log([row(1, "unlocked", true)]),
      "POST /auth/logout": () => { throw new TypeError("network down"); },
    });
    render(<StaffPortal />);
    await screen.findByText("reason number 1");
    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
    expect(await screen.findByText(/server session may still be active/)).toBeTruthy();
    expect(screen.queryByText("reason number 1")).toBeNull();
    expect(screen.getByRole("button", { name: "Sign in" })).toBeTruthy();
  });

  it("stays signed out when history and audit answers arrive after sign-out", async () => {
    let releaseLog: (r: Response) => void = () => {};
    let releaseCheck: (r: Response) => void = () => {};
    let calls = 0;
    stubBackend({
      "GET /auth/me": () => json(200, ADMIN),
      "GET /staff/attempts": () => {
        if (++calls === 1) return log([]);
        return new Promise<Response>((resolve) => { releaseLog = resolve; });
      },
      "GET /admin/audit/5": () => new Promise<Response>((resolve) => { releaseCheck = resolve; }),
      "POST /auth/logout": () => new Response(null, { status: 204 }),
    });
    render(<StaffPortal />);
    await screen.findByText("No attempts yet.");
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    fireEvent.change(screen.getByLabelText("Attempt number"), { target: { value: "5" } });
    fireEvent.click(screen.getByRole("button", { name: "Check attempt" }));
    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
    await screen.findByRole("button", { name: "Sign in" });
    await act(async () => {
      releaseLog(log([row(9, "unlocked", true)]));
      releaseCheck(json(200, CHECK));
    });
    // both late answers are dropped and the page stays on the sign-in form
    expect(screen.getByRole("button", { name: "Sign in" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Sign out" })).toBeNull();
    expect(screen.queryByText("audit_ada")).toBeNull();
    expect(screen.queryByRole("table")).toBeNull();
    expect(screen.queryByText("reason number 9")).toBeNull();
    expect(screen.queryByLabelText("audit check result")).toBeNull();
  });

  it("never shows a history answer from an earlier session after signing in again", async () => {
    const held: ((r: Response) => void)[] = [];
    let calls = 0;
    stubBackend({
      "GET /auth/me": () => json(200, ISSUER),
      "GET /staff/attempts": () => {
        // the first load answers at once, the refresh and the next session's load are held
        if (++calls === 1) return log([]);
        return new Promise<Response>((resolve) => { held.push(resolve); });
      },
      "POST /auth/logout": () => new Response(null, { status: 204 }),
      "POST /auth/login": () => json(200, ISSUER),
    });
    render(<StaffPortal />);
    await screen.findByText("No attempts yet.");
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
    await screen.findByRole("button", { name: "Sign in" });
    await signIn();
    await screen.findByRole("button", { name: "Sign out" });
    expect(held).toHaveLength(2);
    // the old session's answer arrives while the new session is still loading
    await act(async () => { held[0](log([row(9, "unlocked", true)])); });
    expect(screen.queryByText("reason number 9")).toBeNull();
    expect(screen.queryByText("Unlocked")).toBeNull();
    expect(screen.queryByRole("table")).toBeNull();
    // the new session's own answer still shows
    await act(async () => { held[1](log([row(7, "denied", false)])); });
    expect(await screen.findByText("reason number 7")).toBeTruthy();
    expect(screen.queryByText("reason number 9")).toBeNull();
  });

  it("never shows an audit answer from an earlier session after signing in again", async () => {
    let release: (r: Response) => void = () => {};
    stubBackend({
      "GET /auth/me": () => json(200, ADMIN),
      "GET /staff/attempts": () => log([]),
      "GET /admin/audit/5": () => new Promise<Response>((resolve) => { release = resolve; }),
      "POST /auth/logout": () => new Response(null, { status: 204 }),
      "POST /auth/login": () => json(200, ADMIN),
    });
    render(<StaffPortal />);
    await screen.findByText("No attempts yet.");
    fireEvent.change(screen.getByLabelText("Attempt number"), { target: { value: "5" } });
    fireEvent.click(screen.getByRole("button", { name: "Check attempt" }));
    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
    await screen.findByRole("button", { name: "Sign in" });
    await signIn();
    await screen.findByText("No attempts yet.");
    await act(async () => { release(json(200, CHECK)); });
    expect(screen.queryByLabelText("audit check result")).toBeNull();
    expect(screen.queryByText("Unlocked")).toBeNull();
  });
});

describe("audit check", () => {
  const asRole = (user: object, routes: Record<string, Route> = {}) =>
    stubBackend({ "GET /auth/me": () => json(200, user), "GET /staff/attempts": () => log([]), ...routes });

  async function check(value: string) {
    await screen.findByText("No attempts yet.");
    fireEvent.change(screen.getByLabelText("Attempt number"), { target: { value } });
    fireEvent.click(screen.getByRole("button", { name: "Check attempt" }));
  }

  it("is hidden for an issuer", async () => {
    asRole(ISSUER);
    render(<StaffPortal />);
    await screen.findByText("No attempts yet.");
    expect(screen.queryByText("Audit check")).toBeNull();
    expect(screen.queryByLabelText("Attempt number")).toBeNull();
  });

  it("shows the verdict, outcome, door state, note and hashes for an admin", async () => {
    asRole(ADMIN, { "GET /admin/audit/5": () => json(200, { ...CHECK, note: "on chain while the row says pending" }) });
    render(<StaffPortal />);
    await check("5");
    const result = await screen.findByLabelText("audit check result");
    const shown = within(result);
    expect(shown.getByText("intact")).toBeTruthy();
    expect(shown.getByText("Unlocked")).toBeTruthy();
    expect(shown.getByText("opened")).toBeTruthy();
    expect(shown.getByText("on chain while the row says pending")).toBeTruthy();
    expect(shown.getAllByText("0x" + "11".repeat(32))).toHaveLength(3);
  });

  it("shows a chain that could not be read as unverified", async () => {
    asRole(ADMIN, {
      "GET /admin/audit/5": () => json(200, { ...CHECK, verdict: "chain unavailable", outcome: "unverified", door_opened: null, on_chain_hash: null }),
    });
    render(<StaffPortal />);
    await check("5");
    const shown = within(await screen.findByLabelText("audit check result"));
    expect(shown.getByText("chain unavailable")).toBeTruthy();
    expect(shown.getByText("Unverified (chain could not be read)")).toBeTruthy();
    expect(shown.getByText("not known")).toBeTruthy();
    expect(shown.queryByText("Unlocked")).toBeNull();
  });

  it("never shows Unlocked for an unlocked outcome without door_opened true", async () => {
    asRole(ADMIN, { "GET /admin/audit/5": () => json(200, { ...CHECK, door_opened: null }) });
    render(<StaffPortal />);
    await check("5");
    const shown = within(await screen.findByLabelText("audit check result"));
    expect(shown.queryByText("Unlocked")).toBeNull();
    expect(shown.getByText("Unknown")).toBeTruthy();
  });

  it.each([
    ["a 403", () => json(403, { detail: "admins only" }), "admins only"],
    ["a 404", () => json(404, { detail: "no such attempt, use GET /admin/audit to find deleted rows" }), "no such attempt"],
    ["a 503", () => json(503, { detail: "database unavailable" }), "database unavailable"],
    ["an unreachable backend", () => new Response(null, { status: 502 }), "the backend is not reachable"],
  ])("shows %s as a message and no result", async (_name, route, message) => {
    asRole(ADMIN, { "GET /admin/audit/5": route });
    render(<StaffPortal />);
    await check("5");
    expect(await screen.findByText(message)).toBeTruthy();
    expect(screen.queryByLabelText("audit check result")).toBeNull();
  });

  it.each(["abc", "0", "-3", "1.5", "", "99999999999999999999"])("refuses the id %j without calling the backend", async (value) => {
    const calls = asRole(ADMIN);
    render(<StaffPortal />);
    await check(value);
    expect(await screen.findByText(/whole number above zero/)).toBeTruthy();
    expect(calls.some((c) => c.key.startsWith("GET /admin/audit"))).toBe(false);
  });

  it("never shows a check that arrives after a later invalid submit", async () => {
    let release: (r: Response) => void = () => {};
    asRole(ADMIN, { "GET /admin/audit/5": () => new Promise<Response>((resolve) => { release = resolve; }) });
    render(<StaffPortal />);
    await check("5");
    fireEvent.change(screen.getByLabelText("Attempt number"), { target: { value: "abc" } });
    fireEvent.click(screen.getByRole("button", { name: "Check attempt" }));
    expect(await screen.findByText(/whole number above zero/)).toBeTruthy();
    await act(async () => { release(json(200, CHECK)); });
    expect(screen.queryByLabelText("audit check result")).toBeNull();
    expect(screen.getByText(/whole number above zero/)).toBeTruthy();
  });

  it("shows the attempt id and chicago time, and checks the exact row an admin picks", async () => {
    const calls = asRole(ADMIN, {
      "GET /staff/attempts": () => log([row(5, "unlocked", true), row(6, "denied", false, { decision: "deny", student_id: "TEST-0002", lab_id: "lab-202" })]),
      "GET /admin/audit/6": () => json(200, { ...CHECK, attempt_id: 6, outcome: "denied", door_opened: false }),
    });
    render(<StaffPortal />);
    await screen.findByText("reason number 5");
    expect(screen.getByText("Time (America/Chicago)")).toBeTruthy();
    // 17:06 utc in january is 11:06 in chicago
    expect(screen.getByText("2027-01-06 11:06:00")).toBeTruthy();
    expect(screen.getByText("#6")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Check audit for attempt 6" }));
    const shown = within(await screen.findByLabelText("audit check result"));
    expect(shown.getByText("#6")).toBeTruthy();
    // the row's context stays beside the hashes
    expect(shown.getByText("TEST-0002")).toBeTruthy();
    expect(shown.getByText("lab-202")).toBeTruthy();
    expect(shown.getByText("2027-01-06 11:06:00")).toBeTruthy();
    expect(shown.getByText("Denied")).toBeTruthy();
    expect(shown.getAllByText("0x" + "11".repeat(32))).toHaveLength(3);
    expect(within(screen.getByRole("table")).getByText("#6").closest("tr")!.getAttribute("aria-selected")).toBe("true");
    expect(calls.filter((c) => c.key.startsWith("GET /admin/audit/")).map((c) => c.key)).toEqual(["GET /admin/audit/6"]);
  });

  it("gives an issuer no audit action on the rows", async () => {
    asRole(ISSUER, { "GET /staff/attempts": () => log([row(5, "unlocked", true)]) });
    render(<StaffPortal />);
    await screen.findByText("reason number 5");
    expect(screen.getByText("#5")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Check audit/ })).toBeNull();
    expect(screen.queryByText("Audit")).toBeNull();
  });

  it("shows only the last picked row when two checks overlap", async () => {
    let releaseFirst: (r: Response) => void = () => {};
    asRole(ADMIN, {
      "GET /staff/attempts": () => log([row(5, "unlocked", true), row(6, "denied", false, { decision: "deny" })]),
      "GET /admin/audit/5": () => new Promise<Response>((resolve) => { releaseFirst = resolve; }),
      "GET /admin/audit/6": () => json(200, { ...CHECK, attempt_id: 6, outcome: "denied", door_opened: false }),
    });
    render(<StaffPortal />);
    await screen.findByText("reason number 5");
    fireEvent.click(screen.getByRole("button", { name: "Check audit for attempt 5" }));
    fireEvent.click(screen.getByRole("button", { name: "Check audit for attempt 6" }));
    const shown = within(await screen.findByLabelText("audit check result"));
    expect(shown.getByText("#6")).toBeTruthy();
    await act(async () => { releaseFirst(json(200, CHECK)); });
    expect(within(screen.getByLabelText("audit check result")).getByText("#6")).toBeTruthy();
    expect(within(screen.getByLabelText("audit check result")).queryByText("Unlocked")).toBeNull();
  });

  it("never shows an answer about a different attempt than the one picked", async () => {
    asRole(ADMIN, {
      "GET /staff/attempts": () => log([row(6, "denied", false, { decision: "deny" })]),
      "GET /admin/audit/6": () => json(200, CHECK),
    });
    render(<StaffPortal />);
    await screen.findByText("reason number 6");
    fireEvent.click(screen.getByRole("button", { name: "Check audit for attempt 6" }));
    expect(await screen.findByText(/answered about a different attempt/)).toBeTruthy();
    expect(screen.queryByLabelText("audit check result")).toBeNull();
  });
  it("returns to sign-in on a 401", async () => {
    asRole(ADMIN, { "GET /admin/audit/5": () => json(401, { detail: "not signed in" }) });
    render(<StaffPortal />);
    await check("5");
    expect(await screen.findByRole("button", { name: "Sign in" })).toBeTruthy();
    await waitFor(() => expect(screen.queryByText("audit_ada")).toBeNull());
  });
});
