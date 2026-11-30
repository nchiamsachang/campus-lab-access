import { mkdir, writeFile } from "node:fs/promises";
import { network } from "hardhat";
import { actionIdFor, runWithTwoAdmins } from "./lib/approvals.ts";

const connection = await network.create();
// a deploy to the throwaway in-process chain would save an address that no longer exists
if (connection.networkName !== "localhost") {
  throw new Error("deploy only to the local node: npm run deploy:local");
}
const { ethers } = connection;

// hardhat node test accounts stand in for issuers and the recorder until their keystores exist
const [admin1, admin2, enrollment, safety, labPermission, recorder] = await ethers.getSigners();

// fresh random input for the domain salt, the contract mixes in its block, public by design
const saltInput = ethers.hexlify(ethers.randomBytes(32));
const access = await ethers.deployContract("CampusLabAccess", [
  [admin1.address, admin2.address],
  [enrollment.address, safety.address, labPermission.address],
  recorder.address,
  saltInput,
]);
await access.waitForDeployment();
const deploymentSalt = await access.deploymentSalt();
if (deploymentSalt === ethers.ZeroHash || deploymentSalt === saltInput) {
  throw new Error("the deployed contract did not derive a fresh salt");
}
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

for (const s of schedules) {
  const labId = ethers.id(LAB);
  const role = ethers.id(s.role);

  // a successful transaction may only record an approval, so the helper checks the events
  const epoch = await access.scheduleEpoch(labId, role);
  const actionId = actionIdFor(access, "setSchedule", ["bytes32", "bytes32", "uint8", "uint16", "uint16", "uint64"], [
    labId, role, s.days, s.open, s.close, epoch,
  ]);
  await runWithTwoAdmins(access, `${LAB} ${s.role}`, actionId, [admin1, admin2], (admin) =>
    access.connect(admin).setSchedule(labId, role, s.days, s.open, s.close),
  );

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
  deploymentSalt,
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
