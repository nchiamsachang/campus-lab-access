import { AbiCoder, ZeroAddress, keccak256 } from "ethers";
import type { ContractTransactionReceipt, ContractTransactionResponse, LogDescription, Signer } from "ethers";
import type { CampusLabAccess } from "../../types/ethers-contracts/index.ts";

type TwoAdminFunction = "addAdmin" | "removeAdmin" | "addIssuer" | "removeIssuer" | "setRecorder" | "setSchedule";

/** the id the contract builds for a change: keccak256(abi.encode(selector, ...args)). */
export function actionIdFor(access: CampusLabAccess, fn: TwoAdminFunction, types: string[], values: unknown[]): string {
  const selector = access.interface.getFunction(fn).selector;
  return keccak256(AbiCoder.defaultAbiCoder().encode(["bytes4", ...types], [selector, ...values]));
}

function eventsIn(access: CampusLabAccess, receipt: ContractTransactionReceipt | null, name: string): LogDescription[] {
  if (receipt === null || receipt.status !== 1) throw new Error("transaction failed");
  return receipt.logs
    .map((log) => access.interface.parseLog(log))
    .filter((parsed): parsed is LogDescription => parsed !== null && parsed.name === name);
}

/** the admin whose approval for this action would still count in the next block, if any. */
async function liveApprover(access: CampusLabAccess, actionId: string, provider: NonNullable<Signer["provider"]>): Promise<string | null> {
  const pending = await access.approvals(actionId);
  if (pending.admin === ZeroAddress || !(await access.isAdmin(pending.admin))) return null;
  if (pending.adminEpoch !== (await access.adminEpoch())) return null;
  const latest = await provider.getBlock("latest");
  if (latest === null) throw new Error("could not read the latest block");
  const nextTimestamp = BigInt(latest.timestamp) + 1n;
  return nextTimestamp <= pending.approvedAt + (await access.APPROVAL_WINDOW()) ? pending.admin : null;
}

/**
 * runs a two-admin change and proves it ran. a successful transaction may only record an
 * approval, so the first call must emit ChangeApproved and the last must emit ChangeExecuted
 * for this action id. if an earlier run left one admin's approval pending, only the other
 * admin is asked, so a rerun never trips AlreadyApproved. callers then check the state.
 */
export async function runWithTwoAdmins(
  access: CampusLabAccess,
  label: string,
  actionId: string,
  admins: [Signer, Signer],
  send: (admin: Signer) => Promise<ContractTransactionResponse>,
): Promise<"both admins" | "resumed"> {
  const [admin1, admin2] = admins;
  if (admin1.provider === null) throw new Error("admin signer has no provider");
  const pending = await liveApprover(access, actionId, admin1.provider);
  const [address1, address2] = [await admin1.getAddress(), await admin2.getAddress()];

  let finisher = admin2;
  let mode: "both admins" | "resumed" = "resumed";
  if (pending === address2) {
    finisher = admin1;
  } else if (pending === null) {
    mode = "both admins";
    const first = await (await send(admin1)).wait();
    const approved = eventsIn(access, first, "ChangeApproved");
    if (approved.length !== 1 || String(approved[0]?.args.actionId) !== actionId || eventsIn(access, first, "ChangeExecuted").length !== 0) {
      throw new Error(`${label}: first approval was not recorded as expected`);
    }
  } else if (pending !== address1) {
    // a third admin started this change, either of ours can finish it
    finisher = admin1;
  }

  const last = await (await send(finisher)).wait();
  const executed = eventsIn(access, last, "ChangeExecuted");
  if (executed.length !== 1 || String(executed[0]?.args.actionId) !== actionId) {
    throw new Error(`${label}: the second approval did not execute the change`);
  }
  return mode;
}
