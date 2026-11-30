import { expect } from "chai";
import { network } from "hardhat";
import { actionIdFor, runWithTwoAdmins } from "../scripts/lib/approvals.ts";

const { ethers, networkHelpers } = await network.create();

const SAFETY = 1;
const DAY = 24 * 60 * 60;

async function deployFixture() {
  const [admin1, admin2, admin3, enrollment, safety, labPermission, recorder, newIssuer] = await ethers.getSigners();
  const access = await ethers.deployContract("CampusLabAccess", [
    [admin1.address, admin2.address, admin3.address],
    [enrollment.address, safety.address, labPermission.address],
    recorder.address,
    ethers.hexlify(ethers.randomBytes(32)),
  ]);
  const id = actionIdFor(access, "addIssuer", ["address", "uint8"], [newIssuer.address, SAFETY]);
  return { access, admin1, admin2, admin3, newIssuer, id };
}

describe("runWithTwoAdmins", function () {
  it("runs a change with both admins and confirms it executed", async function () {
    const { access, admin1, admin2, newIssuer, id } = await networkHelpers.loadFixture(deployFixture);
    const mode = await runWithTwoAdmins(access, "add", id, [admin1, admin2], (a) => access.connect(a).addIssuer(newIssuer.address, SAFETY));
    expect(mode).to.equal("both admins");
    expect(await access.isAuthorizedIssuer(newIssuer.address, SAFETY)).to.equal(true);
  });

  it("finishes a change left half done by an earlier run instead of failing", async function () {
    const { access, admin1, admin2, newIssuer, id } = await networkHelpers.loadFixture(deployFixture);
    // an earlier run stopped after the first admin
    await access.connect(admin1).addIssuer(newIssuer.address, SAFETY);
    const mode = await runWithTwoAdmins(access, "add", id, [admin1, admin2], (a) => access.connect(a).addIssuer(newIssuer.address, SAFETY));
    expect(mode).to.equal("resumed");
    expect(await access.isAuthorizedIssuer(newIssuer.address, SAFETY)).to.equal(true);
  });

  it("uses the first admin when the second one approved earlier", async function () {
    const { access, admin1, admin2, newIssuer, id } = await networkHelpers.loadFixture(deployFixture);
    await access.connect(admin2).addIssuer(newIssuer.address, SAFETY);
    expect(await runWithTwoAdmins(access, "add", id, [admin1, admin2], (a) => access.connect(a).addIssuer(newIssuer.address, SAFETY))).to.equal("resumed");
    expect(await access.isAuthorizedIssuer(newIssuer.address, SAFETY)).to.equal(true);
  });

  it("starts over when the earlier approval has expired", async function () {
    const { access, admin1, admin2, newIssuer, id } = await networkHelpers.loadFixture(deployFixture);
    await access.connect(admin1).addIssuer(newIssuer.address, SAFETY);
    await networkHelpers.time.increase(DAY + 1);
    expect(await runWithTwoAdmins(access, "add", id, [admin1, admin2], (a) => access.connect(a).addIssuer(newIssuer.address, SAFETY))).to.equal("both admins");
    expect(await access.isAuthorizedIssuer(newIssuer.address, SAFETY)).to.equal(true);
  });

  it("starts over when the earlier approver was removed", async function () {
    const { access, admin1, admin2, admin3, newIssuer, id } = await networkHelpers.loadFixture(deployFixture);
    await access.connect(admin3).addIssuer(newIssuer.address, SAFETY);
    await access.connect(admin1).removeAdmin(admin3.address);
    await access.connect(admin2).removeAdmin(admin3.address);
    expect(await runWithTwoAdmins(access, "add", id, [admin1, admin2], (a) => access.connect(a).addIssuer(newIssuer.address, SAFETY))).to.equal("both admins");
    expect(await access.isAuthorizedIssuer(newIssuer.address, SAFETY)).to.equal(true);
  });

  it("refuses to report success when the transactions are for a different action", async function () {
    const { access, admin1, admin2, newIssuer } = await networkHelpers.loadFixture(deployFixture);
    const otherId = actionIdFor(access, "addIssuer", ["address", "uint8"], [newIssuer.address, 2]);
    let error: unknown;
    try {
      await runWithTwoAdmins(access, "add", otherId, [admin1, admin2], (a) => access.connect(a).addIssuer(newIssuer.address, SAFETY));
    } catch (e) {
      error = e;
    }
    expect(String(error)).to.contain("first approval was not recorded as expected");
  });

  it("builds the same action id as the contract", async function () {
    const { access, admin1, newIssuer, id } = await networkHelpers.loadFixture(deployFixture);
    await expect(access.connect(admin1).addIssuer(newIssuer.address, SAFETY))
      .to.emit(access, "ChangeApproved")
      .withArgs(id, admin1.address, access.interface.getFunction("addIssuer").selector);
  });
});
