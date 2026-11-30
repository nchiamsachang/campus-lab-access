// checks credentials with the ethers copy installed in contracts/, the same library a browser wallet would use
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";

const [, , contractsDir, mode, inputFile] = process.argv;
const require = createRequire(path.join(contractsDir, "package.json"));
const { ethers } = require("ethers");
const input = JSON.parse(readFileSync(inputFile, "utf8"));

if (mode === "verify") {
  // recover the signer and recompute the digest from a python-signed credential
  const recovered = ethers.verifyTypedData(input.domain, input.types, input.message, input.signature);
  const hash = ethers.TypedDataEncoder.hash(input.domain, input.types, input.message);
  console.log(JSON.stringify({ recovered, hash }));
} else if (mode === "sign") {
  // sign with a throwaway in-memory key so python can verify an ethers signature
  const wallet = ethers.Wallet.createRandom();
  const message = { ...input.message, issuer: wallet.address };
  const signature = await wallet.signTypedData(input.domain, input.types, message);
  console.log(JSON.stringify({ address: wallet.address, message, signature }));
} else {
  throw new Error(`unknown mode ${mode}`);
}
