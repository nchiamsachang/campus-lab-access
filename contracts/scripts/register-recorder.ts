import { readFile, writeFile } from "node:fs/promises";
import { network } from "hardhat";
import { actionIdFor, runWithTwoAdmins } from "./lib/approvals.ts";

// makes the backend's recorder key the contract's recorder and funds it for gas on the local chain.
// only the public address is read here, never the keystore or its password.
const connection = await network.create();
if (connection.networkName !== "localhost") {
  throw new Error("register the recorder only on the local node: npm run register-recorder:local");
}
const { ethers } = connection;

const DEPLOYMENT_FILE = "deployments/localhost.json";
const ADDRESS_FILE = process.env.RECORDER_ADDRESS_FILE ?? "../backend/recorder-address.json";
// local test ether only, enough for many audit writes
const FUNDING = ethers.parseEther("1");

async function readJson(path: string, hint: string) {
  try {
    return JSON.parse(await readFile(path, "utf8"));
  } catch {
    throw new Error(`could not read ${path}: ${hint}`);
  }
}

const deployment = await readJson(DEPLOYMENT_FILE, "deploy first with npm run deploy:local");
const { address } = await readJson(ADDRESS_FILE, "create the recorder key first with scripts\\create_recorder_key.py in backend/");
const recorder = ethers.getAddress(address);

const access = await ethers.getContractAt("CampusLabAccess", deployment.address);
if ((await access.deploymentSalt()) !== deployment.deploymentSalt) {
  throw new Error(`${DEPLOYMENT_FILE} does not match the contract on chain, deploy again with npm run deploy:local`);
}
const [admin1, admin2] = await ethers.getSigners();

if ((await access.recorder()) === recorder) {
  console.log(`recorder ${recorder} already registered`);
} else {
  const id = actionIdFor(access, "setRecorder", ["address"], [recorder]);
  const how = await runWithTwoAdmins(access, "set recorder", id, [admin1, admin2], (admin) =>
    access.connect(admin).setRecorder(recorder),
  );
  if ((await access.recorder()) !== recorder) throw new Error("the recorder change did not take effect");
  console.log(`recorder ${recorder} registered (${how === "resumed" ? "finished an earlier pending approval" : "two admin approvals"})`);
}

const balance = await ethers.provider.getBalance(recorder);
if (balance < FUNDING / 2n) {
  await (await admin1.sendTransaction({ to: recorder, value: FUNDING })).wait();
  console.log(`funded the recorder with ${ethers.formatEther(FUNDING)} local test ETH for gas`);
}

deployment.recorder = recorder;
await writeFile(DEPLOYMENT_FILE, JSON.stringify(deployment, null, 2) + "\n");
console.log(`updated ${DEPLOYMENT_FILE}`);
