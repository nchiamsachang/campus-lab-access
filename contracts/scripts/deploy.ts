import { mkdir, writeFile } from "node:fs/promises";
import type { ContractTransactionReceipt, LogDescription } from "ethers";
import { network } from "hardhat";

const connection = await network.create();
// a deploy to the throwaway in-process chain would save an address that no longer exists
if (connection.networkName !== "localhost") {
  throw new Error("deploy only to the local node: npm run deploy:local");
}
const { ethers } = connection;

// hardhat node test accounts stand in for issuers and the recorder until their keystores exist
const [admin1, admin2, enrollment, safety, labPermission, recorder] = await ethers.getSigners();

const access = await ethers.deployContract("CampusLabAccess", [
  [admin1.address, admin2.address],
  [enrollment.address, safety.address, labPermission.address],
  recorder.address,
]);
await access.waitForDeployment();
const deployTx = access.deploymentTransaction();
const deployReceipt = deployTx ? await deployTx.wait() : null;

const LAB = "lab-101";
const WEEKDAYS = 0b0011111;
const MONDAY_TO_SATURDAY = 0b0111111;
// hours in America/Chicago minutes since midnight, closing minute excluded
const schedules = [
  { role: "student", days: WEEKDAYS, open: 8 * 60, close: 18 * 60 },
  { role: "assistant", days: MONDAY_TO_SATURDAY, open: 7 * 60, close: 22 * 60 },
];

// a successful transaction may only record an approval, so read the events it emitted
function eventsIn(receipt: ContractTransactionReceipt | null, name: string): LogDescription[] {
  if (receipt === null || receipt.status !== 1) throw new Error("transaction failed");
  return receipt.logs
    .map((log) => access.interface.parseLog(log))
    .filter((parsed): parsed is LogDescription => parsed !== null && parsed.name === name);
}

for (const s of schedules) {
  const labId = ethers.id(LAB);
  const role = ethers.id(s.role);

  // first admin: expect an approval to be recorded and nothing to run
  const first = await (await access.connect(admin1).setSchedule(labId, role, s.days, s.open, s.close)).wait();
  const approved = eventsIn(first, "ChangeApproved");
  const [approval] = approved;
  if (approved.length !== 1 || approval === undefined || eventsIn(first, "ChangeExecuted").length !== 0) {
    throw new Error(`${LAB} ${s.role}: first approval was not recorded as expected`);
  }
  const actionId = String(approval.args.actionId);

  // second admin: expect the same action to run
  const second = await (await access.connect(admin2).setSchedule(labId, role, s.days, s.open, s.close)).wait();
  const executed = eventsIn(second, "ChangeExecuted");
  if (executed.length !== 1 || String(executed[0]?.args.actionId) !== actionId) {
    throw new Error(`${LAB} ${s.role}: second approval did not execute the change`);
  }

  // then confirm the stored schedule is exactly what was asked for
  const stored = await access.getSchedule(labId, role);
  if (!stored.active || Number(stored.daysMask) !== s.days || Number(stored.openMinute) !== s.open || Number(stored.closeMinute) !== s.close) {
    throw new Error(`${LAB} ${s.role}: stored hours do not match the request`);
  }
  console.log(`${LAB} ${s.role}: approval recorded, change executed, hours stored`);
}

const address = await access.getAddress();
const { chainId } = await ethers.provider.getNetwork();
const deployment = {
  contract: "CampusLabAccess",
  address,
  chainId: Number(chainId),
  deployBlock: deployReceipt?.blockNumber ?? null,
  timezone: await access.TIMEZONE(),
  admins: [admin1.address, admin2.address],
  issuers: { enrollment: enrollment.address, safetyTraining: safety.address, labPermission: labPermission.address },
  recorder: recorder.address,
};

await mkdir("deployments", { recursive: true });
await writeFile(`deployments/${connection.networkName}.json`, JSON.stringify(deployment, null, 2) + "\n");
console.log(`CampusLabAccess deployed at ${address} on chain ${chainId}`);
console.log(`saved deployments/${connection.networkName}.json`);
