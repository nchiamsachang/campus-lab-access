import { readFileSync } from "node:fs";

import { Wallet } from "ethers";
import { describe, expect, it } from "vitest";

import { fetchDeployment, tap } from "./api";
import { StudentWallet } from "./wallet";

// runs only from the live harness, which starts the real node and backend and issues the credentials
const LIVE = process.env.LIVE_DEMO_DIR;
const AFTER_REVOKE = process.env.LIVE_EXPECT_REVOKED === "1";

describe.skipIf(!LIVE)("live door check through the real backend", () => {
  it("uses the real wallet and api code against the running backend", async () => {
    const dir = LIVE!;
    const base = "http://127.0.0.1:8000";
    // the harness hands over a throwaway student key so it could issue credentials to its address first
    const wallet = new StudentWallet("TEST-0001", new Wallet(readFileSync(`${dir}/student-key.txt`, "utf8").trim()));
    const deployment = await fetchDeployment(base);
    for (const name of ["enrollment", "safety_training", "lab_permission"]) {
      wallet.importCredential(JSON.parse(readFileSync(`${dir}/${name}.json`, "utf8")), deployment);
    }
    const result = await tap(wallet, "lab-101", deployment, base);
    if (AFTER_REVOKE) {
      expect(result.decision).toBe("deny");
      expect(result.reason).toContain("has been revoked");
    } else {
      expect([result.decision, result.audit]).toEqual(["allow", "confirmed"]);
      const wrongLab = await tap(wallet, "lab-202", deployment, base);
      expect(wrongLab.decision).toBe("deny");
    }
    console.log(`live tap: ${result.decision}, audit ${result.audit}, ${result.reason}`);
  }, 60_000);
});
