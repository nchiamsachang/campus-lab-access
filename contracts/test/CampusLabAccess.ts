import { expect } from "chai";
import { ConstructorFragment, EventFragment, FunctionFragment, type ContractTransactionResponse } from "ethers";
import { network } from "hardhat";

const { ethers, networkHelpers } = await network.create();

type Signer = Awaited<ReturnType<typeof ethers.getSigners>>[number];

const ENROLLMENT = 0;
const SAFETY = 1;
const LAB_PERMISSION = 2;
const LAB = ethers.id("lab-101");
const STUDENT = ethers.id("student");
const WEEKDAYS = 0b0011111;
const MONDAY = 0;
const SATURDAY = 5;
const CREDENTIAL = ethers.id("fictional credential");
const DAY = 24 * 60 * 60;

function newSalt(): string {
  return ethers.hexlify(ethers.randomBytes(32));
}

// same id the contract builds: keccak256(abi.encode(selector, ...args))
function actionId(fn: FunctionFragment, types: string[], values: unknown[]): string {
  return ethers.keccak256(ethers.AbiCoder.defaultAbiCoder().encode(["bytes4", ...types], [fn.selector, ...values]));
}

async function deployFixture() {
  const [admin1, admin2, admin3, enrollment, safety, labPermission, recorder, outsider, spare1, spare2] =
    await ethers.getSigners();
  const access = await ethers.deployContract("CampusLabAccess", [
    [admin1.address, admin2.address, admin3.address],
    [enrollment.address, safety.address, labPermission.address],
    recorder.address,
    newSalt(),
  ]);
  return { access, admin1, admin2, admin3, enrollment, safety, labPermission, recorder, outsider, spare1, spare2 };
}

async function deployTwoAdminFixture() {
  const s = await deployFixture();
  const access = await ethers.deployContract("CampusLabAccess", [
    [s.admin1.address, s.admin2.address],
    [s.enrollment.address, s.safety.address, s.labPermission.address],
    s.recorder.address,
    newSalt(),
  ]);
  return { ...s, access };
}

async function withScheduleFixture() {
  const s = await deployFixture();
  // 08:00 up to 18:00, monday to friday
  await s.access.connect(s.admin1).setSchedule(LAB, STUDENT, WEEKDAYS, 480, 1080);
  await s.access.connect(s.admin2).setSchedule(LAB, STUDENT, WEEKDAYS, 480, 1080);
  return s;
}

describe("CampusLabAccess", function () {
  describe("deployment", function () {
    it("stores admins, one issuer per type and the recorder", async function () {
      const { access, admin1, enrollment, safety, labPermission, recorder } =
        await networkHelpers.loadFixture(deployFixture);
      expect(await access.isAdmin(admin1.address)).to.equal(true);
      expect(await access.adminCount()).to.equal(3n);
      expect(await access.isAuthorizedIssuer(enrollment.address, ENROLLMENT)).to.equal(true);
      expect(await access.isAuthorizedIssuer(safety.address, SAFETY)).to.equal(true);
      expect(await access.isAuthorizedIssuer(labPermission.address, LAB_PERMISSION)).to.equal(true);
      expect(await access.recorder()).to.equal(recorder.address);
      expect(await access.TIMEZONE()).to.equal("America/Chicago");
      expect(await access.requiredCredentialTypes()).to.deep.equal([0n, 1n, 2n]);
    });

    it("rejects fewer than two admins", async function () {
      const { admin1, enrollment, safety, labPermission, recorder } = await networkHelpers.loadFixture(deployFixture);
      const factory = await ethers.getContractFactory("CampusLabAccess");
      await expect(
        factory.deploy([admin1.address], [enrollment.address, safety.address, labPermission.address], recorder.address, newSalt()),
      ).to.be.revertedWithCustomError(factory, "TooFewAdmins");
    });

    it("rejects a missing issuer type", async function () {
      const { admin1, admin2, enrollment, safety, recorder } = await networkHelpers.loadFixture(deployFixture);
      const factory = await ethers.getContractFactory("CampusLabAccess");
      await expect(
        factory.deploy([admin1.address, admin2.address], [enrollment.address, safety.address, ethers.ZeroAddress], recorder.address, newSalt()),
      ).to.be.revertedWithCustomError(factory, "ZeroAddress");
    });

    it("rejects one address filling all three issuer roles", async function () {
      const { admin1, admin2, enrollment, recorder } = await networkHelpers.loadFixture(deployFixture);
      const factory = await ethers.getContractFactory("CampusLabAccess");
      await expect(
        factory.deploy([admin1.address, admin2.address], [enrollment.address, enrollment.address, enrollment.address], recorder.address, newSalt()),
      ).to.be.revertedWithCustomError(factory, "AddressInUse");
    });

    it("rejects an address reused across roles", async function () {
      const { admin1, admin2, enrollment, safety, labPermission, recorder } = await networkHelpers.loadFixture(deployFixture);
      const factory = await ethers.getContractFactory("CampusLabAccess");
      const issuers: [string, string, string] = [enrollment.address, safety.address, labPermission.address];
      const bad: [string[], [string, string, string], string][] = [
        [[admin1.address, admin1.address], issuers, recorder.address],
        [[admin1.address, enrollment.address], issuers, recorder.address],
        [[admin1.address, admin2.address], issuers, admin1.address],
        [[admin1.address, admin2.address], issuers, safety.address],
        [[admin1.address, admin2.address], [admin1.address, safety.address, labPermission.address], recorder.address],
      ];
      for (const args of bad) {
        await expect(factory.deploy(...args, newSalt())).to.be.revertedWithCustomError(factory, "AddressInUse");
      }
      await expect(
        factory.deploy([admin1.address, admin2.address], issuers, ethers.ZeroAddress, newSalt()),
      ).to.be.revertedWithCustomError(factory, "ZeroAddress");
    });

    it("derives a fresh salt even when the same input is reused", async function () {
      const { admin1, admin2, enrollment, safety, labPermission, recorder } = await networkHelpers.loadFixture(deployFixture);
      const input = newSalt();
      const args = [[admin1.address, admin2.address], [enrollment.address, safety.address, labPermission.address], recorder.address, input] as const;
      const first = await ethers.deployContract("CampusLabAccess", [...args]);
      const second = await ethers.deployContract("CampusLabAccess", [...args]);
      const [a, b] = [await first.deploymentSalt(), await second.deploymentSalt()];
      expect(a).to.not.equal(ethers.ZeroHash);
      expect(a).to.not.equal(input);
      expect(a).to.not.equal(b);
    });

    it("rejects a zero deployment salt", async function () {
      const { admin1, admin2, enrollment, safety, labPermission, recorder } = await networkHelpers.loadFixture(deployFixture);
      const factory = await ethers.getContractFactory("CampusLabAccess");
      await expect(
        factory.deploy([admin1.address, admin2.address], [enrollment.address, safety.address, labPermission.address], recorder.address, ethers.ZeroHash),
      ).to.be.revertedWithCustomError(factory, "ZeroValue");
    });

  });

  describe("two-admin approval", function () {
    it("does not run a change after one admin", async function () {
      const { access, admin1, spare1 } = await networkHelpers.loadFixture(deployFixture);
      await expect(access.connect(admin1).addIssuer(spare1.address, SAFETY)).to.emit(access, "ChangeApproved");
      expect(await access.isAuthorizedIssuer(spare1.address, SAFETY)).to.equal(false);
    });

    it("runs a change when a second admin approves the same values", async function () {
      const { access, admin1, admin2, spare1 } = await networkHelpers.loadFixture(deployFixture);
      await access.connect(admin1).addIssuer(spare1.address, SAFETY);
      await expect(access.connect(admin2).addIssuer(spare1.address, SAFETY))
        .to.emit(access, "ChangeExecuted")
        .and.to.emit(access, "IssuerAdded")
        .withArgs(spare1.address, SAFETY);
      expect(await access.isAuthorizedIssuer(spare1.address, SAFETY)).to.equal(true);
    });

    it("refuses the same admin approving twice", async function () {
      const { access, admin1, spare1 } = await networkHelpers.loadFixture(deployFixture);
      await access.connect(admin1).addIssuer(spare1.address, SAFETY);
      await expect(access.connect(admin1).addIssuer(spare1.address, SAFETY)).to.be.revertedWithCustomError(
        access,
        "AlreadyApproved",
      );
    });

    it("does not combine approvals for different values", async function () {
      const { access, admin1, admin2, spare1 } = await networkHelpers.loadFixture(deployFixture);
      await access.connect(admin1).addIssuer(spare1.address, SAFETY);
      await access.connect(admin2).addIssuer(spare1.address, ENROLLMENT);
      expect((await access.getIssuer(spare1.address)).registered).to.equal(false);
    });

    it("ignores an approval older than 24 hours and only records a new one", async function () {
      const { access, admin1, admin2, spare1 } = await networkHelpers.loadFixture(deployFixture);
      await access.connect(admin1).addIssuer(spare1.address, SAFETY);
      await networkHelpers.time.increase(DAY + 1);
      // the call succeeds, so tools must look for ChangeExecuted rather than a successful receipt
      await expect(access.connect(admin2).addIssuer(spare1.address, SAFETY))
        .to.emit(access, "ChangeApproved")
        .and.not.to.emit(access, "ChangeExecuted");
      expect(await access.isAuthorizedIssuer(spare1.address, SAFETY)).to.equal(false);
    });

    it("accepts a second approval at exactly 24 hours", async function () {
      const { access, admin1, admin2, spare1 } = await networkHelpers.loadFixture(deployFixture);
      await access.connect(admin1).addIssuer(spare1.address, SAFETY);
      const approvedAt = (await access.approvals(actionId(access.interface.getFunction("addIssuer"), ["address", "uint8"], [spare1.address, SAFETY]))).approvedAt;
      await networkHelpers.time.setNextBlockTimestamp(approvedAt + BigInt(DAY));
      await access.connect(admin2).addIssuer(spare1.address, SAFETY);
      expect(await access.isAuthorizedIssuer(spare1.address, SAFETY)).to.equal(true);
    });

    it("names the function in each approval event", async function () {
      const { access, admin1, spare1 } = await networkHelpers.loadFixture(deployFixture);
      const id = actionId(access.interface.getFunction("addIssuer"), ["address", "uint8"], [spare1.address, SAFETY]);
      await expect(access.connect(admin1).addIssuer(spare1.address, SAFETY))
        .to.emit(access, "ChangeApproved")
        .withArgs(id, admin1.address, access.interface.getFunction("addIssuer").selector);
    });

    it("does not combine approvals across different functions", async function () {
      const { access, admin1, admin2, recorder, spare1 } = await networkHelpers.loadFixture(deployFixture);
      await access.connect(admin1).addAdmin(spare1.address);
      await access.connect(admin2).setRecorder(spare1.address);
      expect(await access.isAdmin(spare1.address)).to.equal(false);
      expect(await access.recorder()).to.equal(recorder.address);
    });

    it("ignores the old approval of an admin who was removed and added back", async function () {
      const { access, admin1, admin2, admin3, spare1 } = await networkHelpers.loadFixture(deployFixture);
      await access.connect(admin3).addIssuer(spare1.address, SAFETY);
      await access.connect(admin1).removeAdmin(admin3.address);
      await access.connect(admin2).removeAdmin(admin3.address);
      await access.connect(admin1).addAdmin(admin3.address);
      await access.connect(admin2).addAdmin(admin3.address);
      expect(await access.isAdmin(admin3.address)).to.equal(true);

      await access.connect(admin1).addIssuer(spare1.address, SAFETY);
      expect(await access.isAuthorizedIssuer(spare1.address, SAFETY)).to.equal(false);
    });

    it("re-checks the admin minimum when a pending removal is approved", async function () {
      const { access, admin1, admin2, admin3 } = await networkHelpers.loadFixture(deployFixture);
      await access.connect(admin1).removeAdmin(admin3.address);
      await access.connect(admin1).removeAdmin(admin2.address);
      await access.connect(admin3).removeAdmin(admin2.address);
      expect(await access.adminCount()).to.equal(2n);
      // the first removal is still pending, but it would leave one admin
      await expect(access.connect(admin3).removeAdmin(admin3.address)).to.be.revertedWithCustomError(
        access,
        "TooFewAdmins",
      );
    });

    it("re-checks the last issuer of a type when a pending removal is approved", async function () {
      const { access, admin1, admin2, enrollment, spare1 } = await networkHelpers.loadFixture(deployFixture);
      await access.connect(admin1).addIssuer(spare1.address, ENROLLMENT);
      await access.connect(admin2).addIssuer(spare1.address, ENROLLMENT);
      await access.connect(admin1).removeIssuer(enrollment.address);
      await access.connect(admin1).removeIssuer(spare1.address);
      await access.connect(admin2).removeIssuer(enrollment.address);
      await expect(access.connect(admin2).removeIssuer(spare1.address))
        .to.be.revertedWithCustomError(access, "LastIssuerOfType")
        .withArgs(ENROLLMENT);
      expect(await access.isAuthorizedIssuer(spare1.address, ENROLLMENT)).to.equal(true);
    });

    it("lets an admin cancel only their own approval", async function () {
      const { access, admin1, admin2, outsider, spare1 } = await networkHelpers.loadFixture(deployFixture);
      const id = actionId(access.interface.getFunction("addIssuer"), ["address", "uint8"], [spare1.address, SAFETY]);
      await access.connect(admin1).addIssuer(spare1.address, SAFETY);
      await expect(access.connect(admin2).cancelApproval(id)).to.be.revertedWithCustomError(
        access,
        "NoApprovalToCancel",
      );
      await expect(access.connect(outsider).cancelApproval(id)).to.be.revertedWithCustomError(access, "NotAdmin");
      await expect(access.connect(admin1).cancelApproval(id))
        .to.emit(access, "ApprovalCancelled")
        .withArgs(id, admin1.address);
      // admin2 now only records a fresh approval
      await access.connect(admin2).addIssuer(spare1.address, SAFETY);
      expect(await access.isAuthorizedIssuer(spare1.address, SAFETY)).to.equal(false);
    });

    it("rejects removing an address that is not an admin", async function () {
      const { access, admin1, outsider } = await networkHelpers.loadFixture(deployFixture);
      await expect(access.connect(admin1).removeAdmin(outsider.address))
        .to.be.revertedWithCustomError(access, "NotAnAdmin")
        .withArgs(outsider.address);
    });

    it("rejects the zero address in later changes", async function () {
      const { access, admin1 } = await networkHelpers.loadFixture(deployFixture);
      for (const call of [
        access.connect(admin1).addAdmin(ethers.ZeroAddress),
        access.connect(admin1).addIssuer(ethers.ZeroAddress, SAFETY),
        access.connect(admin1).setRecorder(ethers.ZeroAddress),
      ]) {
        await expect(call).to.be.revertedWithCustomError(access, "ZeroAddress");
      }
    });

    it("accepts a second approval just inside 24 hours", async function () {
      const { access, admin1, admin2, spare1 } = await networkHelpers.loadFixture(deployFixture);
      await access.connect(admin1).addIssuer(spare1.address, SAFETY);
      await networkHelpers.time.increase(DAY - 10);
      await access.connect(admin2).addIssuer(spare1.address, SAFETY);
      expect(await access.isAuthorizedIssuer(spare1.address, SAFETY)).to.equal(true);
    });

    it("ignores approvals made before an admin was removed", async function () {
      const { access, admin1, admin2, admin3, spare1 } = await networkHelpers.loadFixture(deployFixture);
      await access.connect(admin3).addIssuer(spare1.address, SAFETY);
      await access.connect(admin1).removeAdmin(admin3.address);
      await access.connect(admin2).removeAdmin(admin3.address);
      expect(await access.isAdmin(admin3.address)).to.equal(false);

      // admin3's earlier approval no longer counts, so this only records a new one
      await access.connect(admin1).addIssuer(spare1.address, SAFETY);
      expect(await access.isAuthorizedIssuer(spare1.address, SAFETY)).to.equal(false);
      await access.connect(admin2).addIssuer(spare1.address, SAFETY);
      expect(await access.isAuthorizedIssuer(spare1.address, SAFETY)).to.equal(true);
    });

    it("needs two admins for every admin, issuer, recorder and hours change", async function () {
      const { access, admin1, admin2, enrollment, spare1, spare2 } = await networkHelpers.loadFixture(deployFixture);
      // a second enrollment issuer so one can be removed
      await access.connect(admin1).addIssuer(spare2.address, ENROLLMENT);
      await access.connect(admin2).addIssuer(spare2.address, ENROLLMENT);

      const changes: { name: string; send: (admin: Signer) => Promise<ContractTransactionResponse>; applied: () => Promise<boolean> }[] = [
        { name: "addAdmin", send: (a) => access.connect(a).addAdmin(spare1.address), applied: () => access.isAdmin(spare1.address) },
        { name: "removeAdmin", send: (a) => access.connect(a).removeAdmin(spare1.address), applied: async () => !(await access.isAdmin(spare1.address)) },
        {
          name: "removeIssuer",
          send: (a) => access.connect(a).removeIssuer(enrollment.address),
          applied: async () => !(await access.isAuthorizedIssuer(enrollment.address, ENROLLMENT)),
        },
        { name: "setRecorder", send: (a) => access.connect(a).setRecorder(spare1.address), applied: async () => (await access.recorder()) === spare1.address },
        {
          name: "setSchedule",
          send: (a) => access.connect(a).setSchedule(LAB, STUDENT, WEEKDAYS, 480, 1080),
          applied: async () => (await access.getSchedule(LAB, STUDENT)).active,
        },
      ];
      for (const { name, send, applied } of changes) {
        await send(admin1);
        expect(await applied(), `${name} ran with one admin`).to.equal(false);
        await send(admin2);
        expect(await applied(), `${name} did not run with two admins`).to.equal(true);
      }
    });

    it("refuses every admin action from a non-admin", async function () {
      const { access, outsider, spare1, enrollment } = await networkHelpers.loadFixture(deployFixture);
      const calls = [
        access.connect(outsider).addAdmin(spare1.address),
        access.connect(outsider).removeAdmin(spare1.address),
        access.connect(outsider).addIssuer(spare1.address, SAFETY),
        access.connect(outsider).removeIssuer(enrollment.address),
        access.connect(outsider).setRecorder(spare1.address),
        access.connect(outsider).setSchedule(LAB, STUDENT, WEEKDAYS, 480, 1080),
        access.connect(outsider).clearSchedule(LAB, STUDENT),
      ];
      for (const call of calls) {
        await expect(call).to.be.revertedWithCustomError(access, "NotAdmin");
      }
    });
  });

  describe("admins and issuers", function () {
    it("authorizes an issuer only for its own type", async function () {
      const { access, safety } = await networkHelpers.loadFixture(deployFixture);
      expect(await access.isAuthorizedIssuer(safety.address, SAFETY)).to.equal(true);
      expect(await access.isAuthorizedIssuer(safety.address, ENROLLMENT)).to.equal(false);
      expect(await access.isAuthorizedIssuer(safety.address, LAB_PERMISSION)).to.equal(false);
    });

    it("rejects giving an issuer a second type", async function () {
      const { access, admin1, safety } = await networkHelpers.loadFixture(deployFixture);
      await expect(access.connect(admin1).addIssuer(safety.address, ENROLLMENT)).to.be.revertedWithCustomError(
        access,
        "IssuerAlreadyActive",
      );
    });

    it("lets a removed issuer return only with its original type", async function () {
      const { access, admin1, admin2, enrollment, spare1 } = await networkHelpers.loadFixture(deployFixture);
      await access.connect(admin1).addIssuer(spare1.address, ENROLLMENT);
      await access.connect(admin2).addIssuer(spare1.address, ENROLLMENT);
      await access.connect(admin1).removeIssuer(enrollment.address);
      await access.connect(admin2).removeIssuer(enrollment.address);

      await expect(access.connect(admin1).addIssuer(enrollment.address, SAFETY)).to.be.revertedWithCustomError(
        access,
        "IssuerTypeMismatch",
      );
      await access.connect(admin1).addIssuer(enrollment.address, ENROLLMENT);
      await access.connect(admin2).addIssuer(enrollment.address, ENROLLMENT);
      expect(await access.isAuthorizedIssuer(enrollment.address, ENROLLMENT)).to.equal(true);
    });

    it("rejects an admin or the recorder as an issuer", async function () {
      const { access, admin1, admin2, recorder } = await networkHelpers.loadFixture(deployFixture);
      await expect(access.connect(admin1).addIssuer(admin2.address, SAFETY)).to.be.revertedWithCustomError(
        access,
        "AddressInUse",
      );
      await expect(access.connect(admin1).addIssuer(recorder.address, SAFETY)).to.be.revertedWithCustomError(
        access,
        "AddressInUse",
      );
    });

    it("rejects an issuer or the recorder as an admin or recorder", async function () {
      const { access, admin1, safety, recorder } = await networkHelpers.loadFixture(deployFixture);
      await expect(access.connect(admin1).addAdmin(safety.address)).to.be.revertedWithCustomError(access, "AddressInUse");
      await expect(access.connect(admin1).addAdmin(recorder.address)).to.be.revertedWithCustomError(access, "AddressInUse");
      await expect(access.connect(admin1).setRecorder(safety.address)).to.be.revertedWithCustomError(access, "AddressInUse");
    });

    it("rejects removing the last issuer of a type", async function () {
      const { access, admin1, labPermission } = await networkHelpers.loadFixture(deployFixture);
      await expect(access.connect(admin1).removeIssuer(labPermission.address))
        .to.be.revertedWithCustomError(access, "LastIssuerOfType")
        .withArgs(LAB_PERMISSION);
    });

    it("rejects going below two admins", async function () {
      const { access, admin1, admin2 } = await networkHelpers.loadFixture(deployTwoAdminFixture);
      await expect(access.connect(admin1).removeAdmin(admin2.address)).to.be.revertedWithCustomError(
        access,
        "TooFewAdmins",
      );
    });
  });

  describe("revocations", function () {
    it("lets the issuer revoke its credential", async function () {
      const { access, safety } = await networkHelpers.loadFixture(deployFixture);
      await expect(access.connect(safety).revoke(CREDENTIAL))
        .to.emit(access, "CredentialRevoked")
        .withArgs(safety.address, SAFETY, CREDENTIAL);
      expect(await access.isRevoked(safety.address, CREDENTIAL)).to.equal(true);
    });

    it("leaves unrelated credentials unrevoked", async function () {
      const { access, safety } = await networkHelpers.loadFixture(deployFixture);
      await access.connect(safety).revoke(CREDENTIAL);
      expect(await access.isRevoked(safety.address, ethers.id("another credential"))).to.equal(false);
    });

    it("does not let one issuer revoke another issuer's credential", async function () {
      const { access, safety, enrollment } = await networkHelpers.loadFixture(deployFixture);
      // the safety office submits a hash that belongs to an enrollment credential
      await access.connect(safety).revoke(CREDENTIAL);
      expect(await access.isRevoked(enrollment.address, CREDENTIAL)).to.equal(false);
    });

    it("takes the type from the registry, not the caller", async function () {
      const { access, labPermission } = await networkHelpers.loadFixture(deployFixture);
      const revoke = access.interface.getFunction("revoke");
      expect(revoke.inputs.map((input) => input.type)).to.deep.equal(["bytes32"]);
      await expect(access.connect(labPermission).revoke(CREDENTIAL))
        .to.emit(access, "CredentialRevoked")
        .withArgs(labPermission.address, LAB_PERMISSION, CREDENTIAL);
    });

    it("refuses revocations from admins, the recorder, outsiders and removed issuers", async function () {
      const { access, admin1, admin2, recorder, outsider, enrollment, spare1 } =
        await networkHelpers.loadFixture(deployFixture);
      await access.connect(admin1).addIssuer(spare1.address, ENROLLMENT);
      await access.connect(admin2).addIssuer(spare1.address, ENROLLMENT);
      await access.connect(admin1).removeIssuer(enrollment.address);
      await access.connect(admin2).removeIssuer(enrollment.address);

      for (const caller of [admin1, recorder, outsider, enrollment]) {
        await expect(access.connect(caller).revoke(CREDENTIAL)).to.be.revertedWithCustomError(
          access,
          "NotActiveIssuer",
        );
      }
    });

    it("keeps a revocation after its issuer is removed", async function () {
      const { access, admin1, admin2, enrollment, spare1 } = await networkHelpers.loadFixture(deployFixture);
      await access.connect(enrollment).revoke(CREDENTIAL);
      await access.connect(admin1).addIssuer(spare1.address, ENROLLMENT);
      await access.connect(admin2).addIssuer(spare1.address, ENROLLMENT);
      await access.connect(admin1).removeIssuer(enrollment.address);
      await access.connect(admin2).removeIssuer(enrollment.address);
      expect(await access.isRevoked(enrollment.address, CREDENTIAL)).to.equal(true);
    });

    it("rejects a zero hash, a repeat revocation, and has no way to undo one", async function () {
      const { access, safety } = await networkHelpers.loadFixture(deployFixture);
      await expect(access.connect(safety).revoke(ethers.ZeroHash)).to.be.revertedWithCustomError(access, "ZeroValue");
      await access.connect(safety).revoke(CREDENTIAL);
      await expect(access.connect(safety).revoke(CREDENTIAL)).to.be.revertedWithCustomError(access, "AlreadyRevoked");
      const names = access.interface.fragments.filter(FunctionFragment.isFunction).map((f) => f.name);
      expect(names.filter((n: string) => /unrevoke|restore|reinstate/i.test(n))).to.deep.equal([]);
    });
  });

  describe("lab hours", function () {
    it("allows the opening minute and the last minute before closing", async function () {
      const { access } = await networkHelpers.loadFixture(withScheduleFixture);
      expect(await access.isWithinHours(LAB, STUDENT, MONDAY, 480)).to.equal(true);
      expect(await access.isWithinHours(LAB, STUDENT, MONDAY, 1079)).to.equal(true);
    });

    it("denies the minute before opening and the closing minute", async function () {
      const { access } = await networkHelpers.loadFixture(withScheduleFixture);
      expect(await access.isWithinHours(LAB, STUDENT, MONDAY, 479)).to.equal(false);
      expect(await access.isWithinHours(LAB, STUDENT, MONDAY, 1080)).to.equal(false);
    });

    it("denies days outside the schedule, unknown roles and unknown labs", async function () {
      const { access } = await networkHelpers.loadFixture(withScheduleFixture);
      expect(await access.isWithinHours(LAB, STUDENT, SATURDAY, 600)).to.equal(false);
      expect(await access.isWithinHours(LAB, ethers.id("visitor"), MONDAY, 600)).to.equal(false);
      expect(await access.isWithinHours(ethers.id("lab-202"), STUDENT, MONDAY, 600)).to.equal(false);
    });

    it("keeps separate hours for each role", async function () {
      const { access, admin1, admin2 } = await networkHelpers.loadFixture(withScheduleFixture);
      const assistant = ethers.id("assistant");
      // saturday only, 09:00 up to 12:00
      await access.connect(admin1).setSchedule(LAB, assistant, 1 << SATURDAY, 540, 720);
      await access.connect(admin2).setSchedule(LAB, assistant, 1 << SATURDAY, 540, 720);
      expect(await access.isWithinHours(LAB, assistant, SATURDAY, 600)).to.equal(true);
      expect(await access.isWithinHours(LAB, STUDENT, SATURDAY, 600)).to.equal(false);
      expect(await access.isWithinHours(LAB, assistant, MONDAY, 600)).to.equal(false);
    });

    it("supports a whole-day schedule up to midnight", async function () {
      const { access, admin1, admin2 } = await networkHelpers.loadFixture(deployFixture);
      await access.connect(admin1).setSchedule(LAB, STUDENT, 0x7f, 0, 1440);
      await access.connect(admin2).setSchedule(LAB, STUDENT, 0x7f, 0, 1440);
      expect(await access.isWithinHours(LAB, STUDENT, 6, 0)).to.equal(true);
      expect(await access.isWithinHours(LAB, STUDENT, 6, 1439)).to.equal(true);
    });

    it("rejects invalid schedules", async function () {
      const { access, admin1 } = await networkHelpers.loadFixture(deployFixture);
      const invalid: [number, number, number][] = [
        [0, 480, 1080], // no days
        [128, 480, 1080], // a day bit past sunday
        [WEEKDAYS, 600, 600], // opens and closes at once
        [WEEKDAYS, 1080, 480], // overnight window
        [WEEKDAYS, 480, 1441], // closes after midnight
      ];
      for (const [days, open, close] of invalid) {
        await expect(access.connect(admin1).setSchedule(LAB, STUDENT, days, open, close)).to.be.revertedWithCustomError(
          access,
          "InvalidSchedule",
        );
      }
      await expect(
        access.connect(admin1).setSchedule(ethers.ZeroHash, STUDENT, WEEKDAYS, 480, 1080),
      ).to.be.revertedWithCustomError(access, "ZeroValue");
      await expect(
        access.connect(admin1).setSchedule(LAB, ethers.ZeroHash, WEEKDAYS, 480, 1080),
      ).to.be.revertedWithCustomError(access, "ZeroValue");
    });

    it("rejects an impossible time in a query", async function () {
      const { access } = await networkHelpers.loadFixture(withScheduleFixture);
      await expect(access.isWithinHours(LAB, STUDENT, 7, 600)).to.be.revertedWithCustomError(access, "InvalidTime");
      await expect(access.isWithinHours(LAB, STUDENT, MONDAY, 1440)).to.be.revertedWithCustomError(access, "InvalidTime");
    });

    it("keeps the old hours until a wider replacement gets a second approval", async function () {
      const { access, admin1, admin2 } = await networkHelpers.loadFixture(withScheduleFixture);
      await access.connect(admin1).setSchedule(LAB, STUDENT, 0x7f, 0, 1440);
      expect(await access.isWithinHours(LAB, STUDENT, SATURDAY, 600)).to.equal(false);
      await access.connect(admin2).setSchedule(LAB, STUDENT, 0x7f, 0, 1440);
      expect(await access.isWithinHours(LAB, STUDENT, SATURDAY, 600)).to.equal(true);
    });

    it("lets one admin remove a role's hours", async function () {
      const { access, admin1 } = await networkHelpers.loadFixture(withScheduleFixture);
      await expect(access.connect(admin1).clearSchedule(LAB, STUDENT))
        .to.emit(access, "ScheduleCleared")
        .withArgs(LAB, STUDENT, admin1.address);
      expect(await access.isWithinHours(LAB, STUDENT, MONDAY, 600)).to.equal(false);
      await expect(access.connect(admin1).clearSchedule(LAB, STUDENT)).to.be.revertedWithCustomError(access, "NoSchedule");
    });

    it("denies every day and minute for a lab and role that never had hours", async function () {
      const { access } = await networkHelpers.loadFixture(deployFixture);
      expect((await access.getSchedule(LAB, STUDENT)).active).to.equal(false);
      for (let day = 0; day <= 6; day++) {
        for (const minute of [0, 480, 720, 1439]) {
          expect(await access.isWithinHours(LAB, STUDENT, day, minute), `day ${day} minute ${minute}`).to.equal(false);
        }
      }
    });

    it("denies every day and minute after a role's hours are removed", async function () {
      const { access, admin1 } = await networkHelpers.loadFixture(withScheduleFixture);
      await access.connect(admin1).clearSchedule(LAB, STUDENT);
      for (let day = 0; day <= 6; day++) {
        for (const minute of [0, 480, 720, 1079, 1439]) {
          expect(await access.isWithinHours(LAB, STUDENT, day, minute), `day ${day} minute ${minute}`).to.equal(false);
        }
      }
    });

    it("does not let an approval made before removal restore the hours", async function () {
      const { access, admin1, admin2, admin3 } = await networkHelpers.loadFixture(withScheduleFixture);
      // admin1 starts widening the hours, then admin3 removes them in an emergency
      await access.connect(admin1).setSchedule(LAB, STUDENT, 0x7f, 0, 1440);
      await access.connect(admin3).clearSchedule(LAB, STUDENT);

      // admin2 alone cannot finish admin1's older approval
      await expect(access.connect(admin2).setSchedule(LAB, STUDENT, 0x7f, 0, 1440))
        .to.emit(access, "ChangeApproved")
        .and.not.to.emit(access, "ScheduleSet");
      expect(await access.isWithinHours(LAB, STUDENT, MONDAY, 600)).to.equal(false);

      // a fresh approval from a second admin is required
      await expect(access.connect(admin1).setSchedule(LAB, STUDENT, 0x7f, 0, 1440)).to.emit(access, "ScheduleSet");
      expect(await access.isWithinHours(LAB, STUDENT, MONDAY, 600)).to.equal(true);
    });

    it("does not replay a completed approval after the hours are removed", async function () {
      const { access, admin1 } = await networkHelpers.loadFixture(withScheduleFixture);
      await access.connect(admin1).clearSchedule(LAB, STUDENT);
      // the fixture's own two approvals were used up, so this only records a new one
      await expect(access.connect(admin1).setSchedule(LAB, STUDENT, WEEKDAYS, 480, 1080)).not.to.emit(
        access,
        "ScheduleSet",
      );
      expect(await access.isWithinHours(LAB, STUDENT, MONDAY, 600)).to.equal(false);
    });

    it("voids pending approvals when the hours change another way", async function () {
      const { access, admin1, admin2, admin3 } = await networkHelpers.loadFixture(withScheduleFixture);
      await access.connect(admin1).setSchedule(LAB, STUDENT, 0x7f, 0, 1440);
      // the hours are narrowed with two other approvals in the meantime
      await access.connect(admin2).setSchedule(LAB, STUDENT, WEEKDAYS, 540, 1020);
      await access.connect(admin3).setSchedule(LAB, STUDENT, WEEKDAYS, 540, 1020);
      await expect(access.connect(admin2).setSchedule(LAB, STUDENT, 0x7f, 0, 1440)).not.to.emit(access, "ScheduleSet");
      expect(await access.isWithinHours(LAB, STUDENT, SATURDAY, 600)).to.equal(false);
    });

    it("leaves other roles' pending approvals alone when one role is cleared", async function () {
      const { access, admin1, admin2, admin3 } = await networkHelpers.loadFixture(withScheduleFixture);
      const assistant = ethers.id("assistant");
      await access.connect(admin1).setSchedule(LAB, assistant, WEEKDAYS, 480, 1080);
      await access.connect(admin3).clearSchedule(LAB, STUDENT);
      await expect(access.connect(admin2).setSchedule(LAB, assistant, WEEKDAYS, 480, 1080)).to.emit(access, "ScheduleSet");
    });
  });

  describe("audit log and recorder", function () {
    it("lets the recorder append an audit hash", async function () {
      const { access, recorder } = await networkHelpers.loadFixture(deployFixture);
      const hash = ethers.id("attempt 1");
      await expect(access.connect(recorder).recordAudit(1, hash)).to.emit(access, "AuditRecorded").withArgs(1, hash);
      expect(await access.auditHashOf(1)).to.equal(hash);
    });

    it("rejects a zero hash and overwriting an entry", async function () {
      const { access, recorder } = await networkHelpers.loadFixture(deployFixture);
      await expect(access.connect(recorder).recordAudit(1, ethers.ZeroHash)).to.be.revertedWithCustomError(
        access,
        "ZeroValue",
      );
      await access.connect(recorder).recordAudit(1, ethers.id("attempt 1"));
      await expect(access.connect(recorder).recordAudit(1, ethers.id("tampered")))
        .to.be.revertedWithCustomError(access, "AuditAlreadyRecorded")
        .withArgs(1);
      expect(await access.auditHashOf(1)).to.equal(ethers.id("attempt 1"));
    });

    it("refuses audit writes from anyone but the recorder", async function () {
      const { access, admin1, safety, outsider } = await networkHelpers.loadFixture(deployFixture);
      for (const caller of [admin1, safety, outsider]) {
        await expect(access.connect(caller).recordAudit(1, ethers.id("x"))).to.be.revertedWithCustomError(
          access,
          "NotRecorder",
        );
      }
    });

    it("does not let the recorder manage admins, issuers, the recorder or hours, or revoke", async function () {
      const { access, admin1, recorder, enrollment, spare1 } = await networkHelpers.loadFixture(withScheduleFixture);
      const r = access.connect(recorder);
      const adminCalls = [
        r.addAdmin(spare1.address),
        r.removeAdmin(admin1.address),
        r.addIssuer(spare1.address, SAFETY),
        r.removeIssuer(enrollment.address),
        r.setRecorder(spare1.address),
        r.setSchedule(LAB, STUDENT, 0x7f, 0, 1440),
        r.clearSchedule(LAB, STUDENT),
      ];
      for (const call of adminCalls) {
        await expect(call).to.be.revertedWithCustomError(access, "NotAdmin");
      }
      await expect(r.revoke(CREDENTIAL)).to.be.revertedWithCustomError(access, "NotActiveIssuer");
    });

    it("moves audit rights to a new recorder after two admins approve", async function () {
      const { access, admin1, admin2, recorder, spare1 } = await networkHelpers.loadFixture(deployFixture);
      await access.connect(admin1).setRecorder(spare1.address);
      await access.connect(admin2).setRecorder(spare1.address);
      await expect(access.connect(recorder).recordAudit(1, ethers.id("x"))).to.be.revertedWithCustomError(
        access,
        "NotRecorder",
      );
      await access.connect(spare1).recordAudit(1, ethers.id("x"));
    });
  });

  describe("on-chain data", function () {
    it("accepts and emits only addresses, hashes, numbers and flags, so no names or test IDs fit", async function () {
      const { access } = await networkHelpers.loadFixture(deployFixture);
      // bytes4 is only a function selector, too short to carry a name or id
      const allowed = /^(address|bool|bytes4|bytes32|uint\d+|uint8\[3\]|address\[\]|address\[3\])$/;
      for (const fragment of access.interface.fragments) {
        let label: string;
        if (FunctionFragment.isFunction(fragment) || EventFragment.isEvent(fragment)) label = fragment.name;
        else if (ConstructorFragment.isConstructor(fragment)) label = "constructor";
        else continue;
        for (const input of fragment.inputs) {
          expect(input.type, `${label}.${input.name}`).to.match(allowed);
        }
      }
    });
  });
});
