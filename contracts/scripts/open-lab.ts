import { readFile } from "node:fs/promises";
import { network } from "hardhat";
import { actionIdFor, runWithTwoAdmins } from "./lib/approvals.ts";

// sets the fictional lab-open-demo open every day and every minute for the assistant role, so a demo
// tap works at any hour. only this demo lab is touched, through the normal two-admin approval.
const connection = await network.create();
if (connection.networkName !== "localhost") {
  throw new Error("set the demo lab only on the local node: npm run open-lab:local");
}
const { ethers } = connection;

const LAB = "lab-open-demo";
const ROLE = "assistant";
const DEPLOYMENT_FILE = "deployments/localhost.json";
// every day, monday bit 0 through sunday bit 6
const days = 0b1111111;
// the closing minute is exclusive and may be 1440, so 0 to 1440 includes 00:00 and 23:59
const [open, close] = [0, 24 * 60];

const deployment = JSON.parse(await readFile(DEPLOYMENT_FILE, "utf8").catch(() => {
  throw new Error(`could not read ${DEPLOYMENT_FILE}: deploy first with npm run deploy:local`);
}));
const access = await ethers.getContractAt("CampusLabAccess", deployment.address);
if ((await access.deploymentSalt()) !== deployment.deploymentSalt) {
  throw new Error(`${DEPLOYMENT_FILE} does not match the contract on chain, deploy again with npm run deploy:local`);
}
const [admin1, admin2] = await ethers.getSigners();
const labId = ethers.id(LAB);
const role = ethers.id(ROLE);

const current = await access.getSchedule(labId, role);
if (current.active && Number(current.daysMask) === days && Number(current.openMinute) === open && Number(current.closeMinute) === close) {
  console.log(`${LAB} ${ROLE}: already open every day, 00:00 to 24:00`);
} else {
  if (current.active) console.log(`${LAB} ${ROLE}: replacing this demo lab's earlier hours`);
  const epoch = await access.scheduleEpoch(labId, role);
  const id = actionIdFor(access, "setSchedule", ["bytes32", "bytes32", "uint8", "uint16", "uint16", "uint64"], [labId, role, days, open, close, epoch]);
  await runWithTwoAdmins(access, `${LAB} ${ROLE}`, id, [admin1, admin2], (admin) =>
    access.connect(admin).setSchedule(labId, role, days, open, close),
  );
  const stored = await access.getSchedule(labId, role);
  if (!stored.active || Number(stored.daysMask) !== days || Number(stored.openMinute) !== open || Number(stored.closeMinute) !== close) {
    throw new Error(`${LAB} ${ROLE}: stored hours do not match the request`);
  }
  console.log(`${LAB} ${ROLE}: two admins approved, open every day 00:00 to 24:00`);
}
// the contract's own rule, at both ends of the day, so the last minute is never left closed by mistake
for (const [weekday, minute] of [[0, 0], [6, 0], [6, 1439], [0, 1439]]) {
  if (!(await access.isWithinHours(labId, role, weekday, minute))) {
    throw new Error(`${LAB} ${ROLE}: weekday ${weekday} minute ${minute} is not inside the stored hours`);
  }
}
console.log(`${LAB} ${ROLE}: checked 00:00 and 23:59 on monday and sunday`);
