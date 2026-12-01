import { readFile, writeFile } from "node:fs/promises";
import { network } from "hardhat";
import { actionIdFor, runWithTwoAdmins } from "./lib/approvals.ts";

// registers the issuer tool's keys on the local chain and retires the placeholder issuers.
// only public addresses are read here, never a keystore or password.
const connection = await network.create();
if (connection.networkName !== "localhost") {
  throw new Error("register issuers only on the local node: npm run register-issuers:local");
}
const { ethers } = connection;

const DEPLOYMENT_FILE = "deployments/localhost.json";
const ADDRESSES_FILE = process.env.ISSUER_ADDRESSES ?? "../issuer-tool/addresses.json";
// local test ether only, so issuers can pay gas when they revoke
const FUNDING = ethers.parseEther("1");

type IssuerKey = "enrollment" | "safetyTraining" | "labPermission";
const ISSUERS: { tool: string; key: IssuerKey; typeId: number }[] = [
  { tool: "department", key: "enrollment", typeId: 0 },
  { tool: "safety_office", key: "safetyTraining", typeId: 1 },
  { tool: "faculty_sponsor", key: "labPermission", typeId: 2 },
];

async function readJson(path: string, hint: string) {
  try {
    return JSON.parse(await readFile(path, "utf8"));
  } catch {
    throw new Error(`could not read ${path}: ${hint}`);
  }
}

const deployment = await readJson(DEPLOYMENT_FILE, "deploy first with npm run deploy:local");
const toolAddresses = await readJson(ADDRESSES_FILE, "create the issuer keys first with the issuer tool's init-keys");

const access = await ethers.getContractAt("CampusLabAccess", deployment.address);
if ((await access.deploymentSalt()) !== deployment.deploymentSalt) {
  throw new Error(`${DEPLOYMENT_FILE} does not match the contract on chain, deploy again with npm run deploy:local`);
}
const [admin1, admin2] = await ethers.getSigners();
if (!(await access.isAdmin(admin1.address)) || !(await access.isAdmin(admin2.address))) {
  throw new Error("the first two local accounts are not admins of this deployment");
}

// the original placeholder issuers are remembered so a rerun can still retire them
deployment.placeholderIssuers ??= { ...deployment.issuers };

for (const { tool, key, typeId } of ISSUERS) {
  const entry = toolAddresses[tool];
  if (!entry || entry.typeId !== typeId) {
    throw new Error(`${ADDRESSES_FILE} has no ${tool} key for credential type ${typeId}`);
  }
  const issuer = ethers.getAddress(entry.address);

  if (await access.isAuthorizedIssuer(issuer, typeId)) {
    console.log(`${tool}: ${issuer} already registered`);
  } else {
    const id = actionIdFor(access, "addIssuer", ["address", "uint8"], [issuer, typeId]);
    const how = await runWithTwoAdmins(access, `add ${tool}`, id, [admin1, admin2], (admin) =>
      access.connect(admin).addIssuer(issuer, typeId),
    );
    if (!(await access.isAuthorizedIssuer(issuer, typeId))) throw new Error(`${tool}: registration did not take effect`);
    console.log(`${tool}: registered ${issuer} (${how === "resumed" ? "finished an earlier pending approval" : "two admin approvals"})`);
  }

  // retire the original placeholder and any earlier tool key this deployment registered for the type
  const retire = new Set([deployment.placeholderIssuers[key], deployment.issuers[key]].map((a: string) => ethers.getAddress(a)));
  retire.delete(issuer);
  for (const old of retire) {
    if (!(await access.isAuthorizedIssuer(old, typeId))) continue;
    const id = actionIdFor(access, "removeIssuer", ["address"], [old]);
    await runWithTwoAdmins(access, `retire ${key} ${old}`, id, [admin1, admin2], (admin) =>
      access.connect(admin).removeIssuer(old),
    );
    if (await access.isAuthorizedIssuer(old, typeId)) throw new Error(`${key}: ${old} is still active`);
    console.log(`${tool}: retired earlier issuer ${old}`);
  }
  deployment.issuers[key] = issuer;

  if ((await ethers.provider.getBalance(issuer)) < FUNDING / 2n) {
    await (await admin1.sendTransaction({ to: issuer, value: FUNDING })).wait();
    console.log(`${tool}: funded with ${ethers.formatEther(FUNDING)} local test ETH for revocation gas`);
  }
}

await writeFile(DEPLOYMENT_FILE, JSON.stringify(deployment, null, 2) + "\n");
console.log(`recorder unchanged: ${await access.recorder()} (placeholder until step 8)`);
console.log(`updated ${DEPLOYMENT_FILE}`);
