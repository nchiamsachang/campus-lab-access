import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "./App";
import { DEPLOYMENT_BODY, issue } from "./test-data";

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
    expect(screen.getByText("Avery Quinn (TEST-0001) at lab-101")).toBeTruthy();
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
    await screen.findByText("Checking...");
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
    expect(screen.getByText(/Safety training: imported/)).toBeTruthy();
    const other = new File([JSON.stringify(await issue("0x" + "12".repeat(20), "EnrollmentCredential"))], "enrollment.json", { type: "application/json" });
    fireEvent.change(input, { target: { files: [other] } });
    expect(await screen.findByText(/enrollment.json: this credential was issued to another wallet/)).toBeTruthy();
    expect(screen.getByText("Enrollment: missing")).toBeTruthy();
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
