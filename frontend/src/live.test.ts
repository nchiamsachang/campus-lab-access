import { readFileSync } from "node:fs";

import { Wallet } from "ethers";
import { describe, expect, it } from "vitest";

import { fetchDeployment, fetchDoorStatus, tap } from "./api";
import { StudentWallet } from "./wallet";

// runs only from the live harness, which starts the real node and backend and issues the credentials
const LIVE = process.env.LIVE_DEMO_DIR;
const AFTER_REVOKE = process.env.LIVE_EXPECT_REVOKED === "1";

describe.skipIf(!LIVE)("live door check through the real backend", () => {
  it("uses the real wallet and api code against the running backend", async () => {
    const dir = LIVE!;
    const base = "http://127.0.0.1:8000";
    const read = (name: string) => JSON.parse(readFileSync(`${dir}/${name}.json`, "utf8"));
    // the harness hands over a throwaway student key so it could issue credentials to its address first
    const key = new Wallet(readFileSync(`${dir}/student-key.txt`, "utf8").trim());
    const wallet = new StudentWallet("TEST-0001", key);
    const deployment = await fetchDeployment(base);
    for (const name of ["enrollment", "safety_training", "lab_permission"]) {
      wallet.importCredential(read(name), deployment);
    }

    // the read-only status answers before any tap
    const status = await fetchDoorStatus("lab-101", wallet.credentials, base);
    if (status.kind !== "ok") throw new Error(`door status failed: ${status.message}`);
    expect(status.value.timezone).toBe("America/Chicago");
    expect(status.value.permission).toEqual({ lab_id: "lab-101", role: "assistant", matches_lab: true });
    expect(status.value.hours.schedule).toMatchObject({ open: "07:00", close: "22:00" });
    expect(["within", "outside"]).toContain(status.value.hours.status);

    // the same wallet with a permission for the always-open demo lab
    const open = new StudentWallet("TEST-0001", key);
    for (const name of ["enrollment", "safety_training", "open_permission"]) {
      open.importCredential(read(name), deployment);
    }

    if (AFTER_REVOKE) {
      // the confirmed revocation shows in the status without another tap
      expect(status.value.credentials).toEqual(["valid", "revoked", "valid"]);
      const result = await tap(wallet, "lab-101", deployment, base);
      expect(result.decision).toBe("deny");
      expect(result.reason).toContain("has been revoked");
      // being open every minute never outweighs a revoked credential
      const openRevoked = await tap(open, "lab-open-demo", deployment, base);
      expect([openRevoked.decision, openRevoked.reason]).toEqual(["deny", "safety training credential has been revoked"]);
      console.log(`live taps: lab-101 ${result.reason}, open lab ${openRevoked.reason}`);
      return;
    }

    expect(status.value.credentials).toEqual(["valid", "valid", "valid"]);
    const result = await tap(wallet, "lab-101", deployment, base);
    // lab-101 assistant hours end at 22:00 chicago time, so a late run is denied for the hours instead
    if (status.value.hours.status === "within") {
      expect([result.decision, result.audit]).toEqual(["allow", "confirmed"]);
    } else {
      expect(result.reason).toBe("outside lab hours for the assistant role");
    }
    const wrongLab = await tap(wallet, "lab-202", deployment, base);
    expect(wrongLab.decision).toBe("deny");

    // the same wallet with a permission for the closed demo lab: denied for the hours, nothing else
    const closed = new StudentWallet("TEST-0001", key);
    for (const name of ["enrollment", "safety_training", "closed_permission"]) {
      closed.importCredential(read(name), deployment);
    }
    const closedStatus = await fetchDoorStatus("lab-closed-demo", closed.credentials, base);
    if (closedStatus.kind !== "ok") throw new Error(`door status failed: ${closedStatus.message}`);
    expect(closedStatus.value.credentials).toEqual(["valid", "valid", "valid"]);
    expect(closedStatus.value.hours.status).toBe("outside");
    expect(closedStatus.value.hours.schedule?.open_today).toBe(false);
    const closedTap = await tap(closed, "lab-closed-demo", deployment, base);
    expect([closedTap.decision, closedTap.reason]).toEqual(["deny", "outside lab hours for the assistant role"]);
    // the open demo lab: within hours whatever the time, and allowed with valid credentials
    const openStatus = await fetchDoorStatus("lab-open-demo", open.credentials, base);
    if (openStatus.kind !== "ok") throw new Error(`door status failed: ${openStatus.message}`);
    expect(openStatus.value.hours.status).toBe("within");
    expect(openStatus.value.hours.schedule).toMatchObject({ open: "00:00", close: "24:00", open_today: true });
    expect(openStatus.value.hours.schedule?.days).toHaveLength(7);
    const openTap = await tap(open, "lab-open-demo", deployment, base);
    expect([openTap.decision, openTap.audit]).toEqual(["allow", "confirmed"]);
    // its lab-101 permission is refused there
    const wrongPermission = await tap(wallet, "lab-open-demo", deployment, base);
    expect([wrongPermission.decision, wrongPermission.reason]).toEqual(["deny", "lab permission is for another lab"]);
    console.log(`live taps: lab-101 ${result.decision}, closed lab ${closedTap.decision} (${closedTap.reason}), open lab ${openTap.decision}`);
  }, 60_000);
});
