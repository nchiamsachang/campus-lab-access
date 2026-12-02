import { verifyTypedData } from "ethers";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { DEPLOYMENT, issue } from "./test-data";
import { ImportError, StudentWallet } from "./wallet";

describe("StudentWallet", () => {
  let writes: ReturnType<typeof vi.spyOn>;

  beforeEach(() => {
    writes = vi.spyOn(Storage.prototype, "setItem");
  });

  afterEach(() => {
    // no key, address or credential is ever put in browser storage
    expect(writes).not.toHaveBeenCalled();
    expect(localStorage.length + sessionStorage.length).toBe(0);
    writes.mockRestore();
  });

  it("signs the door challenge so it recovers to its own address", async () => {
    const wallet = new StudentWallet("TEST-0001");
    const nonce = "0x" + "12".repeat(32);
    const signature = await wallet.signDoorChallenge(DEPLOYMENT, nonce, "lab-101");
    const message = { nonce, labId: "lab-101", studentId: "TEST-0001", holder: wallet.address };
    expect(verifyTypedData(DEPLOYMENT.domain, DEPLOYMENT.doorChallengeTypes, message, signature)).toBe(wallet.address);
  });

  it("makes a new address for each wallet, so a reset needs new credentials", () => {
    expect(new StudentWallet("TEST-0001").address).not.toBe(new StudentWallet("TEST-0001").address);
  });

  it("imports a credential issued to it", async () => {
    const wallet = new StudentWallet("TEST-0001");
    expect(wallet.importCredential(await issue(wallet.address), DEPLOYMENT)).toBe("SafetyTrainingCredential");
    expect(wallet.has("SafetyTrainingCredential")).toBe(true);
  });

  it("refuses a credential issued to another wallet", async () => {
    const wallet = new StudentWallet("TEST-0001");
    const doc = await issue(new StudentWallet("TEST-0001").address);
    expect(() => wallet.importCredential(doc, DEPLOYMENT)).toThrow("another wallet");
    expect(wallet.credentials).toHaveLength(0);
  });

  it("refuses a credential for another test id", async () => {
    const wallet = new StudentWallet("TEST-0001");
    const doc = await issue(wallet.address, "SafetyTrainingCredential", { studentId: "TEST-0002" });
    expect(() => wallet.importCredential(doc, DEPLOYMENT)).toThrow("TEST-0002");
  });

  it("refuses a credential for another deployment", async () => {
    const wallet = new StudentWallet("TEST-0001");
    const old = await issue(wallet.address, "SafetyTrainingCredential", {}, { ...DEPLOYMENT.domain, salt: "0x" + "a5".repeat(32) });
    expect(() => wallet.importCredential(old, DEPLOYMENT)).toThrow("different deployment");
  });

  it("refuses an edited credential", async () => {
    const wallet = new StudentWallet("TEST-0001");
    const doc = await issue(wallet.address);
    doc.message.trainingId = "edited-training";
    expect(() => wallet.importCredential(doc, DEPLOYMENT)).toThrow("does not match its issuer");
  });

  it("refuses a genuine credential relabelled as another type", async () => {
    const wallet = new StudentWallet("TEST-0001");
    const enrollment = await issue(wallet.address, "EnrollmentCredential");
    const relabelled = { ...enrollment, primaryType: "LabPermissionCredential" as const };
    expect(() => wallet.importCredential(relabelled, DEPLOYMENT)).toThrow("does not match its label");
    // and with the type id changed too, the backend's definitions no longer match the signature
    const both = { ...relabelled, message: { ...enrollment.message, credentialType: 2 } };
    expect(() => wallet.importCredential(both, DEPLOYMENT)).toThrow(ImportError);
    expect(wallet.has("LabPermissionCredential")).toBe(false);
  });

  it("ignores type definitions inside the file", async () => {
    const wallet = new StudentWallet("TEST-0001");
    const doc = await issue(wallet.address);
    // a file cannot redefine the fields its signature covers
    doc.types = { SafetyTrainingCredential: [{ name: "holder", type: "address" }] };
    expect(wallet.importCredential(doc, DEPLOYMENT)).toBe("SafetyTrainingCredential");
  });

  it("refuses files that are not credentials", () => {
    const wallet = new StudentWallet("TEST-0001");
    for (const junk of [null, 42, { format: "other" }, { format: "campus-lab-credential/1", primaryType: "Admin" }]) {
      expect(() => wallet.importCredential(junk, DEPLOYMENT)).toThrow(ImportError);
    }
  });
});
