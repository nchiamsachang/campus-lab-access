import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "./App";
import { DEPLOYMENT_BODY, issue } from "./test-data";
import { KINDS, type CredentialKind } from "./wallet";

type Answer = object | null | (() => Promise<Response>);

// a stand-in backend: the deployment, a challenge, and a chosen access answer
function stubBackend(answer: Answer, deployment: object | null = DEPLOYMENT_BODY) {
  const calls: { path: string; body?: unknown }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const path = url.replace("/api", "");
    calls.push({ path, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status });
    if (path === "/deployment") return deployment ? json(200, deployment) : json(503, { detail: "chain unavailable" });
    if (path === "/challenges") return json(201, { nonce: "0x" + "12".repeat(32), lab_id: "lab-101" });
    if (path === "/access/check") {
      if (answer === null) throw new TypeError("network down");
      if (typeof answer === "function") return answer();
      return json(200, answer);
    }
    return json(404, {});
  }));
  return calls;
}

async function readyTapButton() {
  const button = (await screen.findByRole("button", { name: "Simulate BearCard Tap" })) as HTMLButtonElement;
  await vi.waitFor(() => expect(button.disabled).toBe(false));
  return button;
}

const credRow = (label: string) => within(screen.getByLabelText("credential status")).getByText(label).closest("li")!.textContent ?? "";

let writes: ReturnType<typeof vi.spyOn>;

beforeEach(() => {
  writes = vi.spyOn(Storage.prototype, "setItem");
});

afterEach(() => {
  // the screens never put anything in browser storage either
  expect(writes).not.toHaveBeenCalled();
  writes.mockRestore();
  cleanup();
  vi.unstubAllGlobals();
});

describe("door screen", () => {
  it("shows Unlocked when the backend allows the tap", async () => {
    const calls = stubBackend({ decision: "allow", reason: "all checks passed", attempt_id: 7, audit: "confirmed" });
    render(<App />);
    fireEvent.click(await readyTapButton());
    expect(await screen.findByText("Unlocked")).toBeTruthy();
    expect(screen.getByText("confirmed")).toBeTruthy();
    expect(screen.getByText("Avery Quinn (TEST-0001) at lab-open-demo")).toBeTruthy();
    // the tap sends the test id, wallet and a signature, never a private key
    const check = calls.find((c) => c.path === "/access/check")!.body as Record<string, unknown>;
    expect(Object.keys(check).sort()).toEqual(["credentials", "holder", "lab_id", "nonce", "signature", "student_id"]);
    expect(JSON.stringify(check)).not.toMatch(/privateKey|mnemonic/i);
  });

  it("shows Access denied with the backend's reason", async () => {
    stubBackend({ decision: "deny", reason: "safety training credential has been revoked", attempt_id: 8, audit: "confirmed" });
    render(<App />);
    fireEvent.click(await readyTapButton());
    expect(await screen.findByText("Access denied")).toBeTruthy();
    expect(screen.getByText("safety training credential has been revoked")).toBeTruthy();
  });

  it("stays locked when the backend cannot be reached during a tap", async () => {
    stubBackend(null);
    render(<App />);
    fireEvent.click(await readyTapButton());
    expect(await screen.findByText("Access denied")).toBeTruthy();
    expect(screen.getByText(/not reachable, so the door stays locked/)).toBeTruthy();
  });

  it("stays locked on a malformed answer", async () => {
    stubBackend(async () => new Response("null", { status: 200 }));
    render(<App />);
    fireEvent.click(await readyTapButton());
    expect(await screen.findByText("Access denied")).toBeTruthy();
    expect(screen.getByText(/no usable answer/)).toBeTruthy();
  });

  it("never shows an allow that arrives after the screen moved on", async () => {
    let release: (r: Response) => void = () => {};
    stubBackend(() => new Promise<Response>((resolve) => { release = resolve; }));
    render(<App />);
    fireEvent.click(await readyTapButton());
    await screen.findByText("Checking access");
    // the controls are locked while a tap is being checked
    expect((screen.getByRole("button", { name: "Reset wallet" }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getAllByRole("combobox")[0] as HTMLSelectElement).disabled).toBe(true);
    release(new Response(JSON.stringify({ decision: "allow", reason: "all checks passed", audit: "confirmed" }), { status: 200 }));
    expect(await screen.findByText("Unlocked")).toBeTruthy();
    // switching student afterwards clears the old answer instead of showing it for someone else
    fireEvent.change(screen.getAllByRole("combobox")[0], { target: { value: "TEST-0002" } });
    expect(screen.queryByText("Unlocked")).toBeNull();
    expect(screen.getByText("Waiting for a tap")).toBeTruthy();
  });

  it("disables tapping and warns when the chain is unavailable", async () => {
    stubBackend(null, null);
    render(<App />);
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Simulate BearCard Tap" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("gives a new wallet address after a reset", async () => {
    stubBackend(null);
    render(<App />);
    const before = screen.getByLabelText("wallet address").textContent;
    fireEvent.click(screen.getByRole("button", { name: "Reset wallet" }));
    expect(screen.getByLabelText("wallet address").textContent).not.toBe(before);
  });

  it("imports a credential file through the screen and refuses one for another wallet", async () => {
    stubBackend(null);
    const { container } = render(<App />);
    await readyTapButton();
    const address = (screen.getByLabelText("wallet address").textContent ?? "").replace("Wallet ", "");
    const input = container.querySelector("input[type=file]") as HTMLInputElement;
    const good = new File([JSON.stringify(await issue(address))], "safety.json", { type: "application/json" });
    fireEvent.change(input, { target: { files: [good] } });
    expect(await screen.findByText("Safety training credential imported")).toBeTruthy();
    expect(credRow("Safety Training")).toContain("Imported");
    const other = new File([JSON.stringify(await issue("0x" + "12".repeat(20), "EnrollmentCredential"))], "enrollment.json", { type: "application/json" });
    fireEvent.change(input, { target: { files: [other] } });
    expect(await screen.findByText(/enrollment.json: this credential was issued to another wallet/)).toBeTruthy();
    expect(credRow("Enrollment")).toContain("Not imported");
  });
});

describe("live credential status", () => {
  const NOW = "2026-12-02T21:30:05-06:00";
  const CLOCK = { now: NOW, timezone: "America/Chicago", weekday: "Wednesday" };
  const statusBody = (states: string[], extra: object = {}) => ({
    ...CLOCK,
    lab_id: "lab-101",
    as_of_block: 5,
    credentials: states.map((status) => ({ credential_type: "x", status })),
    permission: null,
    hours: { status: "no permission", schedule: null },
    ...extra,
  });
  const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status });

  type StatusRoute = (sent: { lab_id: string; credentials: unknown[] }) => Response | Promise<Response>;

  // a stand-in backend with a door status route and an allowing door
  function stubLive(route: StatusRoute) {
    const calls: { path: string; body?: any }[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      const path = url.replace("/api", "");
      const body = init?.body ? JSON.parse(String(init.body)) : undefined;
      calls.push({ path, body });
      if (path === "/deployment") return json(200, DEPLOYMENT_BODY);
      if (path === "/door/status") return route(body);
      if (path === "/challenges") return json(201, { nonce: "0x" + "12".repeat(32), lab_id: "lab-101" });
      if (path === "/access/check") return json(200, { decision: "allow", reason: "all checks passed", attempt_id: 7, audit: "confirmed" });
      return json(404, {});
    }));
    return calls;
  }

  const allValid: StatusRoute = (sent) => json(200, statusBody(sent.credentials.map(() => "valid")));
  const addressShown = () => (screen.getByLabelText("wallet address").textContent ?? "").replace("Wallet ", "");
  const statusCalls = (calls: { path: string }[]) => calls.filter((c) => c.path === "/door/status").length;

  async function importKinds(container: HTMLElement, kinds: CredentialKind[], studentId = "TEST-0001") {
    await readyTapButton();
    const input = container.querySelector("input[type=file]") as HTMLInputElement;
    const files = await Promise.all(kinds.map(async (kind) => new File([JSON.stringify(await issue(addressShown(), kind, { studentId }))], `${kind}.json`)));
    fireEvent.change(input, { target: { files } });
    await screen.findByText(new RegExp(`${KINDS[kinds[kinds.length - 1]]} credential imported`));
  }

  it("shows Not imported until a credential is imported, then Valid with the last check time", async () => {
    stubLive(allValid);
    const { container } = render(<App pollMs={40} />);
    expect(credRow("Safety Training")).toContain("Not imported");
    expect(screen.queryByText(/^Valid$/)).toBeNull();
    await importKinds(container, ["SafetyTrainingCredential"]);
    expect(await screen.findByText("Valid")).toBeTruthy();
    expect(screen.getByLabelText("last status check").textContent).toContain("Last checked 9:30:05 PM");
  });

  it("shows a confirmed revocation without another tap and keeps the wallet, credentials and last tap result", async () => {
    let revoked = false;
    const calls = stubLive((sent) => json(200, statusBody(sent.credentials.map(() => (revoked ? "revoked" : "valid")))));
    const { container } = render(<App pollMs={40} />);
    await importKinds(container, ["SafetyTrainingCredential"]);
    await screen.findByText("Valid");
    fireEvent.click(await readyTapButton());
    expect(await screen.findByText("Unlocked")).toBeTruthy();
    const wallet = addressShown();
    revoked = true;
    expect(await screen.findByText("Revoked on chain")).toBeTruthy();
    // the earlier tap result stays as it was, and polling made no challenge or access check
    expect(screen.getByText("Unlocked")).toBeTruthy();
    expect(screen.getByText("Last tap result")).toBeTruthy();
    expect(addressShown()).toBe(wallet);
    expect(credRow("Safety Training")).toContain("Imported");
    expect(calls.filter((c) => c.path === "/challenges")).toHaveLength(1);
    expect(calls.filter((c) => c.path === "/access/check")).toHaveLength(1);
  });

  it("replaces a green status with Status unavailable when a refresh fails", async () => {
    let fail = false;
    stubLive((sent) => (fail ? json(503, { detail: "chain unavailable", ...CLOCK }) : allValid(sent)));
    const { container } = render(<App pollMs={40} />);
    await importKinds(container, ["SafetyTrainingCredential"]);
    await screen.findByText("Valid");
    fail = true;
    await waitFor(() => expect(screen.queryByText("Valid")).toBeNull());
    expect(screen.getAllByText("Status unavailable").length).toBeGreaterThan(0);
    // the time of the last good check stays, labelled as such
    expect(screen.getByLabelText("last status check").textContent).toContain("Last checked 9:30:05 PM");
  });

  it("never shows a status that is not one it knows as valid", async () => {
    stubLive((sent) => json(200, statusBody(sent.credentials.map(() => "great"))));
    const { container } = render(<App pollMs={40} />);
    await importKinds(container, ["SafetyTrainingCredential"]);
    expect(await within(screen.getByLabelText("credential status")).findByText("Status unavailable")).toBeTruthy();
    expect(screen.queryByText(/^Valid$/)).toBeNull();
  });

  it.each([
    ["expired", "Expired"],
    ["not yet valid", "Not yet valid"],
    ["issuer inactive", "Issuer not active"],
    ["invalid", "Invalid for this deployment"],
  ])("labels a %s credential clearly", async (state, label) => {
    stubLive((sent) => json(200, statusBody(sent.credentials.map(() => state))));
    const { container } = render(<App pollMs={40} />);
    await importKinds(container, ["EnrollmentCredential"]);
    expect(await screen.findByText(label)).toBeTruthy();
    expect(screen.queryByText(/^Valid$/)).toBeNull();
  });

  // answers by holder, so a late answer for one wallet is recognisable on another
  function byHolder(statuses: Record<string, string>, hold: { on: boolean; held: ((r: Response) => void)[] }): StatusRoute {
    return (sent) => {
      const answer = json(200, statusBody(sent.credentials.map((c: any) => statuses[c.message.holder] ?? "valid")));
      if (!hold.on) return answer;
      return new Promise<Response>((resolve) => { hold.held.push(resolve); });
    };
  }

  it("drops a status answer that arrives after switching student", async () => {
    const statuses: Record<string, string> = {};
    const hold = { on: false, held: [] as ((r: Response) => void)[] };
    stubLive(byHolder(statuses, hold));
    const { container } = render(<App pollMs={40} />);
    // the second student holds a revoked credential
    fireEvent.change(screen.getAllByRole("combobox")[0], { target: { value: "TEST-0002" } });
    statuses[addressShown()] = "revoked";
    await importKinds(container, ["SafetyTrainingCredential"], "TEST-0002");
    await screen.findByText("Revoked on chain");
    // the first student's is valid
    fireEvent.change(screen.getAllByRole("combobox")[0], { target: { value: "TEST-0001" } });
    await importKinds(container, ["SafetyTrainingCredential"]);
    await screen.findByText("Valid");
    hold.on = true;
    await waitFor(() => expect(hold.held.length).toBeGreaterThan(0));
    fireEvent.change(screen.getAllByRole("combobox")[0], { target: { value: "TEST-0002" } });
    // the first student's valid answer arrives after the switch and must not show on the second student
    await act(async () => { hold.held[0](json(200, statusBody(["valid"]))); });
    expect(credRow("Safety Training")).toContain("Imported");
    expect(screen.queryByText(/^Valid$/)).toBeNull();
    hold.on = false;
    await act(async () => { hold.held.slice(1).forEach((release) => release(json(200, statusBody(["revoked"])))); });
    expect(await screen.findByText("Revoked on chain")).toBeTruthy();
  });

  it("drops a status answer that arrives after the wallet is reset and refilled", async () => {
    const statuses: Record<string, string> = {};
    const hold = { on: false, held: [] as ((r: Response) => void)[] };
    stubLive(byHolder(statuses, hold));
    const { container } = render(<App pollMs={40} />);
    await importKinds(container, ["SafetyTrainingCredential"]);
    await screen.findByText("Valid");
    hold.on = true;
    await waitFor(() => expect(hold.held.length).toBeGreaterThan(0));
    fireEvent.click(screen.getByRole("button", { name: "Reset wallet" }));
    // the new wallet gets a credential that is expired
    statuses[addressShown()] = "expired";
    await importKinds(container, ["SafetyTrainingCredential"]);
    await act(async () => { hold.held[0](json(200, statusBody(["valid"]))); });
    expect(screen.queryByText(/^Valid$/)).toBeNull();
    hold.on = false;
    await act(async () => { hold.held.slice(1).forEach((release) => release(json(200, statusBody(["expired"])))); });
    expect(await screen.findByText("Expired")).toBeTruthy();
  });
  it("never sends overlapping status requests", async () => {
    const calls = stubLive(() => new Promise<Response>(() => {}));
    render(<App pollMs={10} />);
    await new Promise((r) => setTimeout(r, 150));
    expect(statusCalls(calls)).toBe(1);
  });

  it("sends only the lab and the imported credentials", async () => {
    const calls = stubLive(allValid);
    const { container } = render(<App pollMs={40} />);
    await importKinds(container, ["SafetyTrainingCredential"]);
    await screen.findByText("Valid");
    const sent = calls.filter((c) => c.path === "/door/status").pop()!.body;
    expect(Object.keys(sent).sort()).toEqual(["credentials", "lab_id"]);
    expect(JSON.stringify(sent)).not.toMatch(/privateKey|mnemonic/i);
  });

  it("polls only while visible and refreshes when shown again", async () => {
    const calls = stubLive(allValid);
    const { rerender } = render(<App visible={false} pollMs={20} />);
    await new Promise((r) => setTimeout(r, 100));
    expect(statusCalls(calls)).toBe(0);
    rerender(<App visible={true} pollMs={20} />);
    await waitFor(() => expect(statusCalls(calls)).toBeGreaterThan(0));
    // a hidden browser tab pauses it too
    Object.defineProperty(document, "visibilityState", { configurable: true, get: () => "hidden" });
    act(() => { document.dispatchEvent(new Event("visibilitychange")); });
    await new Promise((r) => setTimeout(r, 40));
    const paused = statusCalls(calls);
    await new Promise((r) => setTimeout(r, 100));
    expect(statusCalls(calls)).toBe(paused);
    Object.defineProperty(document, "visibilityState", { configurable: true, get: () => "visible" });
    act(() => { document.dispatchEvent(new Event("visibilitychange")); });
    await waitFor(() => expect(statusCalls(calls)).toBeGreaterThan(paused));
  });

  it("shows nothing from before a pause as current when the door view returns", async () => {
    let hold = false;
    stubLive((sent) => (hold ? new Promise<Response>(() => {}) : allValid(sent)));
    const { container, rerender } = render(<App pollMs={40} />);
    await importKinds(container, ["SafetyTrainingCredential"]);
    await screen.findByText("Valid");
    rerender(<App visible={false} pollMs={40} />);
    hold = true;
    rerender(<App visible={true} pollMs={40} />);
    // the answer after the pause has not come yet, so the old green is gone
    expect(await within(screen.getByLabelText("credential status")).findByText("Checking status...")).toBeTruthy();
    expect(screen.queryByText(/^Valid$/)).toBeNull();
  });
  it.each([
    ["2026-07-01T00:05:03-05:00", "Wednesday", "Wed, Jul 1, 2026, 12:05:03 AM CDT"],
    ["2026-12-02T12:00:00-06:00", "Wednesday", "Wed, Dec 2, 2026, 12:00:00 PM CST"],
  ])("formats the backend time %s for people without using the browser clock", async (now, weekday, shown) => {
    stubLive(() => json(200, { ...statusBody([]), now, weekday }));
    render(<App pollMs={40} />);
    expect(await within(screen.getByLabelText("lab clock")).findByText(shown)).toBeTruthy();
  });

  it("shows a short wallet address, copies the full one, and keeps reset under wallet settings", async () => {
    stubLive(allValid);
    const writeText = vi.fn(async () => {});
    vi.stubGlobal("navigator", { ...navigator, clipboard: { writeText } });
    render(<App pollMs={40} />);
    const full = addressShown();
    expect(screen.getByText(`${full.slice(0, 6)}…${full.slice(-4)}`)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Copy address" }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(full));
    expect(screen.getByRole("button", { name: "Reset wallet" }).closest("details")?.querySelector("summary")?.textContent).toBe("Wallet settings");
  });
  describe("lab clock and hours", () => {
    const schedule = (openToday: boolean) => ({ days: ["Monday", "Tuesday"], open: "07:00", close: "22:00", open_today: openToday });
    const permission = (matches = true) => ({ lab_id: "lab-101", role: "assistant", matches_lab: matches });

    it("shows the backend's chicago time, the role and within hours", async () => {
      stubLive((sent) => json(200, statusBody(sent.credentials.map(() => "valid"), { permission: permission(), hours: { status: "within", schedule: schedule(true) } })));
      const { container } = render(<App pollMs={40} />);
      await importKinds(container, ["LabPermissionCredential"]);
      const hours = within(screen.getByLabelText("lab hours"));
      expect(await hours.findByText("Within hours")).toBeTruthy();
      expect(within(screen.getByLabelText("lab clock")).getByText("Wed, Dec 2, 2026, 9:30:05 PM CST")).toBeTruthy();
      expect(hours.getByText("assistant")).toBeTruthy();
      expect(hours.getByText(/Open today 07:00–22:00/)).toBeTruthy();
      expect(screen.getByText(/within hours alone does not open the door/)).toBeTruthy();
    });

    it("starts on the open demo lab and has no explainer section", async () => {
      stubLive(allValid);
      render(<App pollMs={40} />);
      const lab = screen.getAllByRole("combobox")[1] as HTMLSelectElement;
      expect(lab.value).toBe("lab-open-demo");
      expect(lab.selectedOptions[0].textContent).toBe("Demo lab — Open 24/7");
      expect(screen.queryByText("How this demo works")).toBeNull();
    });

    it("says Open 24/7 only for a stored schedule of every day and every minute", async () => {
      const allDays = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
      stubLive((sent) => json(200, statusBody(sent.credentials.map(() => "valid"), {
        permission: permission(), hours: { status: "within", schedule: { days: allDays, open: "00:00", close: "24:00", open_today: true } },
      })));
      const { container } = render(<App pollMs={40} />);
      await importKinds(container, ["LabPermissionCredential"]);
      expect(await within(screen.getByLabelText("lab hours")).findByText("Open 24/7")).toBeTruthy();
    });

    it.each([
      ["every day but closing at 22:00", ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"], "00:00", "22:00"],
      ["all day but not on sunday", ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"], "00:00", "24:00"],
    ])("never says Open 24/7 for a schedule %s", async (_name, days, open, close) => {
      stubLive((sent) => json(200, statusBody(sent.credentials.map(() => "valid"), {
        permission: permission(), hours: { status: "within", schedule: { days, open, close, open_today: true } },
      })));
      const { container } = render(<App pollMs={40} />);
      await importKinds(container, ["LabPermissionCredential"]);
      expect(await within(screen.getByLabelText("lab hours")).findByText("Within hours")).toBeTruthy();
      expect(screen.queryByText("Open 24/7")).toBeNull();
    });
    it("shows outside allowed hours and closed today", async () => {
      stubLive((sent) => json(200, statusBody(sent.credentials.map(() => "valid"), { permission: permission(), hours: { status: "outside", schedule: schedule(false) } })));
      const { container } = render(<App pollMs={40} />);
      await importKinds(container, ["LabPermissionCredential"]);
      const hours = within(screen.getByLabelText("lab hours"));
      expect(await hours.findByText("Outside allowed hours")).toBeTruthy();
      expect(hours.getByText(/Closed today/)).toBeTruthy();
    });

    it("shows no schedule", async () => {
      stubLive((sent) => json(200, statusBody(sent.credentials.map(() => "valid"), { permission: permission(), hours: { status: "no schedule", schedule: null } })));
      const { container } = render(<App pollMs={40} />);
      await importKinds(container, ["LabPermissionCredential"]);
      expect(await within(screen.getByLabelText("lab hours")).findByText("No schedule")).toBeTruthy();
    });

    it("flags a permission for a different lab", async () => {
      stubLive((sent) => json(200, statusBody(sent.credentials.map(() => "valid"), { permission: permission(false), hours: { status: "outside", schedule: null } })));
      const { container } = render(<App pollMs={40} />);
      await importKinds(container, ["LabPermissionCredential"]);
      fireEvent.change(screen.getAllByRole("combobox")[1], { target: { value: "lab-closed-demo" } });
      expect(await screen.findByText(/for lab-101, not lab-closed-demo, so the door will refuse it/)).toBeTruthy();
    });

    it("shows Status unavailable for the hours when the chain is down, keeping the backend clock", async () => {
      stubLive(() => json(503, { detail: "chain unavailable", ...CLOCK }));
      render(<App pollMs={40} />);
      const hours = within(screen.getByLabelText("lab hours"));
      expect(await hours.findByText("Status unavailable")).toBeTruthy();
      expect(within(screen.getByLabelText("lab clock")).getByText("Wed, Dec 2, 2026, 9:30:05 PM CST")).toBeTruthy();
    });

    it("rejects a within-hours answer that has no schedule", async () => {
      stubLive((sent) => json(200, statusBody(sent.credentials.map(() => "valid"), { permission: permission(), hours: { status: "within", schedule: null } })));
      const { container } = render(<App pollMs={40} />);
      await importKinds(container, ["LabPermissionCredential"]);
      await waitFor(() => expect(document.querySelector(".hours")?.textContent).toContain("Status unavailable"));
      expect(screen.queryByText("Within hours")).toBeNull();
    });
  });
});

describe("readable states", () => {
  it("says the backend is not reachable when the dev server answers 502", async () => {
    stubBackend(async () => new Response("", { status: 502 }));
    render(<App />);
    fireEvent.click(await readyTapButton());
    expect(await screen.findByText("Access denied")).toBeTruthy();
    expect(screen.getByText(/the backend is not reachable, so the door stays locked/)).toBeTruthy();
  });

  it("confirms when the address is copied", async () => {
    stubBackend(null);
    const writeText = vi.fn(async () => {});
    vi.stubGlobal("navigator", { ...navigator, clipboard: { writeText } });
    render(<App />);
    fireEvent.click(screen.getByRole("button", { name: "Copy address" }));
    expect(await screen.findByText("Address copied for Avery Quinn.")).toBeTruthy();
    expect(writeText).toHaveBeenCalledWith((screen.getByLabelText("wallet address").textContent ?? "").replace("Wallet ", ""));
  });
});
