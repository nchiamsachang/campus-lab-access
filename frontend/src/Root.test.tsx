import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import Root from "./Root";
import { DEPLOYMENT_BODY } from "./test-data";

const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status });

function stubBackend(signedIn: boolean) {
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const key = `${init?.method ?? "GET"} ${url.replace("/api", "").split("?")[0]}`;
    if (key === "GET /deployment") return json(200, DEPLOYMENT_BODY);
    if (key === "GET /auth/me") return signedIn ? json(200, { username: "log_ivy", role: "issuer", issuer_type: "safety_training" }) : json(401, { detail: "not signed in" });
    if (key === "GET /staff/attempts") return json(200, { chain_checked: true, attempts: [] });
    return json(404, { detail: "not found" });
  }));
}

const view = (name: "door" | "staff") => document.querySelector<HTMLElement>(`[data-view="${name}"]`)!;

let writes: ReturnType<typeof vi.spyOn>;

beforeEach(() => {
  writes = vi.spyOn(Storage.prototype, "setItem");
});

afterEach(() => {
  expect(writes).not.toHaveBeenCalled();
  writes.mockRestore();
  cleanup();
  vi.unstubAllGlobals();
});

describe("view switch", () => {
  it("starts on the door demo and switches both ways", async () => {
    stubBackend(false);
    render(<Root />);
    expect(view("door").hidden).toBe(false);
    expect(view("staff").hidden).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Staff Portal" }));
    expect(view("door").hidden).toBe(true);
    expect(view("staff").hidden).toBe(false);
    expect(await screen.findByRole("button", { name: "Sign in" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Staff Portal" }).getAttribute("aria-current")).toBe("page");
    expect(screen.getByRole("button", { name: "Door Demo" }).getAttribute("aria-current")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Door Demo" }));
    expect(view("door").hidden).toBe(false);
    expect(view("staff").hidden).toBe(true);
  });

  it("keeps the same wallet address after a round trip", async () => {
    stubBackend(false);
    render(<Root />);
    const before = screen.getByLabelText("wallet address").textContent;
    expect(before).toMatch(/^0x[0-9a-fA-F]{40}$/);
    fireEvent.click(screen.getByRole("button", { name: "Staff Portal" }));
    fireEvent.click(screen.getByRole("button", { name: "Door Demo" }));
    expect(screen.getByLabelText("wallet address").textContent).toBe(before);
  });

  it("keeps staff data off the door view", async () => {
    stubBackend(true);
    render(<Root />);
    fireEvent.click(screen.getByRole("button", { name: "Staff Portal" }));
    expect(await screen.findByText("log_ivy")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Door Demo" }));
    // the staff screen is hidden, and the door screen shows none of its data
    expect(view("staff").hidden).toBe(true);
    expect(view("door").textContent).not.toContain("log_ivy");
    expect(view("door").querySelector("table")).toBeNull();
  });

  it("keeps staff signed in across a switch and says so next to Sign out", async () => {
    stubBackend(true);
    render(<Root />);
    fireEvent.click(screen.getByRole("button", { name: "Staff Portal" }));
    expect(await screen.findByText(/does not sign you out/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Door Demo" }));
    fireEvent.click(screen.getByRole("button", { name: "Staff Portal" }));
    expect(screen.getByText("log_ivy")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Sign out" })).toBeTruthy();
  });
});
