import { readFile } from "node:fs/promises";
import { network } from "hardhat";
import { actionIdFor, runWithTwoAdmins } from "./lib/approvals.ts";

// sets hours for the fictional lab-closed-demo that exclude today and tomorrow in chicago, so a tap there
// is denied for the hours reason. only this demo lab is touched, through the normal two-admin approval.
const connection = await network.create();
if (connection.networkName !== "localhost") {
  throw new Error("set the demo lab only on the local node: npm run closed-lab:local");
}
const { ethers } = connection;

const LAB = "lab-closed-demo";
const ROLE = "assistant";
const DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const DEPLOYMENT_FILE = "deployments/localhost.json";

// only picks which days to leave out; the door still decides with the backend's own clock
const shortDay = new Intl.DateTimeFormat("en-US", { timeZone: "America/Chicago", weekday: "long" }).format(new Date());
const today = DAY_NAMES.indexOf(shortDay);
if (today < 0) throw new Error(`could not read today's weekday in America/Chicago (${shortDay})`);
const tomorrow = (today + 1) % 7;
// tomorrow is left out too, so a demo that runs past midnight is still outside hours
const days = 0b1111111 & ~(1 << today) & ~(1 << tomorrow);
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
const openDays = DAY_NAMES.filter((_, bit) => days & (1 << bit)).join(", ");

const current = await access.getSchedule(labId, role);
if (current.active && Number(current.daysMask) === days && Number(current.openMinute) === open && Number(current.closeMinute) === close) {
  console.log(`${LAB} ${ROLE}: already open only on ${openDays}, closed today (${DAY_NAMES[today]})`);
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
  console.log(`${LAB} ${ROLE}: two admins approved, open only on ${openDays}, closed today (${DAY_NAMES[today]}) and tomorrow`);
}
