// shared fictional test data shaped like GET /deployment and the issuer tool's credential files
import { Wallet } from "ethers";

import type { Credential, CredentialKind, Deployment } from "./wallet";

const COMMON = [
  { name: "credentialId", type: "bytes32" },
  { name: "credentialType", type: "uint8" },
  { name: "issuer", type: "address" },
  { name: "holder", type: "address" },
  { name: "studentId", type: "string" },
  { name: "validFrom", type: "uint64" },
  { name: "validUntil", type: "uint64" },
];

export const DEPLOYMENT: Deployment = {
  domain: {
    name: "CampusLabAccess",
    version: "1",
    chainId: 31337,
    verifyingContract: "0x5FbDB2315678afecb367f032d93F642f64180aa3",
    salt: "0x" + "5a".repeat(32),
  },
  credentialTypes: {
    EnrollmentCredential: [...COMMON, { name: "department", type: "string" }],
    SafetyTrainingCredential: [...COMMON, { name: "trainingId", type: "string" }],
    LabPermissionCredential: [...COMMON, { name: "labId", type: "string" }, { name: "accessRole", type: "string" }],
  },
  typeIds: { EnrollmentCredential: 0, SafetyTrainingCredential: 1, LabPermissionCredential: 2 },
  doorChallengeTypes: {
    DoorChallenge: [
      { name: "nonce", type: "bytes32" },
      { name: "labId", type: "string" },
      { name: "studentId", type: "string" },
      { name: "holder", type: "address" },
    ],
  },
};

// the same body the backend returns from GET /deployment
export const DEPLOYMENT_BODY = {
  domain: DEPLOYMENT.domain,
  credential_types: DEPLOYMENT.credentialTypes,
  type_ids: DEPLOYMENT.typeIds,
  door_challenge_types: DEPLOYMENT.doorChallengeTypes,
};

const FIELDS: Record<CredentialKind, Record<string, string>> = {
  EnrollmentCredential: { department: "Computer Science" },
  SafetyTrainingCredential: { trainingId: "general-lab-safety" },
  LabPermissionCredential: { labId: "lab-101", accessRole: "student" },
};

/** a fictional credential signed by a throwaway issuer key. */
export async function issue(
  holder: string,
  kind: CredentialKind = "SafetyTrainingCredential",
  overrides: Record<string, string | number> = {},
  domain = DEPLOYMENT.domain,
): Promise<Credential> {
  const issuer = Wallet.createRandom();
  const message = {
    credentialId: "0x" + "ab".repeat(32),
    credentialType: DEPLOYMENT.typeIds[kind],
    issuer: issuer.address,
    holder,
    studentId: "TEST-0001",
    validFrom: 1_800_000_000,
    validUntil: 1_800_000_000 + 86_400,
    ...FIELDS[kind],
    ...overrides,
  };
  const types = { [kind]: DEPLOYMENT.credentialTypes[kind] };
  const signature = await issuer.signTypedData(domain, types, message);
  return { format: "campus-lab-credential/1", domain, primaryType: kind, types, message, signature, credentialHash: "0x" + "00".repeat(32) };
}
