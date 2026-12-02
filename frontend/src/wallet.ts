import { Wallet, getAddress, hexlify, randomBytes, verifyTypedData, type TypedDataDomain, type TypedDataField } from "ethers";

export type CredentialKind = "EnrollmentCredential" | "SafetyTrainingCredential" | "LabPermissionCredential";

export const KINDS: Record<CredentialKind, string> = {
  EnrollmentCredential: "Enrollment",
  SafetyTrainingCredential: "Safety training",
  LabPermissionCredential: "Lab permission",
};

/** the backend's own signing domain and type definitions, from GET /deployment. */
export interface Deployment {
  domain: TypedDataDomain;
  credentialTypes: Record<CredentialKind, TypedDataField[]>;
  typeIds: Record<CredentialKind, number>;
  doorChallengeTypes: Record<string, TypedDataField[]>;
}

export interface Credential {
  format: string;
  domain: TypedDataDomain;
  primaryType: CredentialKind;
  types: Record<string, TypedDataField[]>;
  message: Record<string, string | number> & { holder: string; issuer: string; studentId: string; credentialType: number };
  signature: string;
  credentialHash: string;
}

export class ImportError extends Error {}

function sameDomain(a: TypedDataDomain, b: TypedDataDomain): boolean {
  return (
    a.name === b.name &&
    a.version === b.version &&
    Number(a.chainId) === Number(b.chainId) &&
    String(a.verifyingContract) === String(b.verifyingContract) &&
    String(a.salt) === String(b.salt)
  );
}

/**
 * one fictional student's simulated wallet. the key is made from fresh random bytes in the browser and
 * lives only in this object's memory: it is never written to browser storage, logged or sent anywhere,
 * so a reload or reset makes a new address and its credentials must be issued again.
 */
export class StudentWallet {
  readonly testId: string;
  readonly #key: Wallet;
  readonly #credentials = new Map<CredentialKind, Credential>();

  constructor(testId: string, key?: Wallet) {
    this.testId = testId;
    this.#key = key ?? new Wallet(hexlify(randomBytes(32)));
  }

  get address(): string {
    return this.#key.address;
  }

  get credentials(): Credential[] {
    return [...this.#credentials.values()];
  }

  has(kind: CredentialKind): boolean {
    return this.#credentials.has(kind);
  }

  /**
   * check an issued credential file belongs to this wallet and deployment, then keep it in memory.
   * the signature is checked with the backend's type definitions, never the file's. whether its issuer
   * is authorized and not revoked is checked by the backend and the chain at the door.
   */
  importCredential(document: unknown, deployment: Deployment): CredentialKind {
    const doc = document as Credential;
    if (typeof doc !== "object" || doc === null || doc.format !== "campus-lab-credential/1") {
      throw new ImportError("not a campus lab credential file");
    }
    const kind = doc.primaryType;
    if (!(kind in KINDS) || !(kind in deployment.credentialTypes)) throw new ImportError("unknown credential type");
    if (!doc.domain || !sameDomain(doc.domain, deployment.domain)) {
      throw new ImportError("this credential was issued for a different deployment, issue it again");
    }
    if (typeof doc.message !== "object" || doc.message === null || doc.message.credentialType !== deployment.typeIds[kind]) {
      throw new ImportError("the credential's type does not match its label");
    }
    let holder: string;
    try {
      holder = getAddress(String(doc.message.holder));
    } catch {
      throw new ImportError("the credential has no valid holder address");
    }
    if (holder !== this.address) throw new ImportError("this credential was issued to another wallet");
    if (doc.message.studentId !== this.testId) {
      throw new ImportError(`this credential is for ${doc.message.studentId}, not ${this.testId}`);
    }
    let signer: string;
    try {
      signer = verifyTypedData(deployment.domain, { [kind]: deployment.credentialTypes[kind] }, doc.message, doc.signature);
    } catch {
      throw new ImportError("the credential's signature is malformed");
    }
    if (signer !== doc.message.issuer) throw new ImportError("the credential's signature does not match its issuer");
    this.#credentials.set(kind, doc);
    return kind;
  }

  /** sign the door's one-time challenge for this lab, test id and wallet. */
  signDoorChallenge(deployment: Deployment, nonce: string, labId: string): Promise<string> {
    const message = { nonce, labId, studentId: this.testId, holder: this.address };
    return this.#key.signTypedData(deployment.domain, deployment.doorChallengeTypes, message);
  }
}
