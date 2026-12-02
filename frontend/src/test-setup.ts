// tests only: under jsdom, node's crypto returns buffers from another realm, which ethers' byte checks
// reject. these hooks hand ethers plain arrays instead. the browser build uses web crypto and never loads this.
import { createHash, createHmac, pbkdf2Sync, randomBytes as nodeRandomBytes } from "node:crypto";

import { computeHmac, pbkdf2, randomBytes, sha256, sha512 } from "ethers";

const plain = (bytes: Uint8Array) => new Uint8Array(bytes);

randomBytes.register((length) => plain(nodeRandomBytes(length)));
computeHmac.register((algorithm, key, data) => plain(createHmac(algorithm, key).update(data).digest()));
sha256.register((data) => plain(createHash("sha256").update(data).digest()));
sha512.register((data) => plain(createHash("sha512").update(data).digest()));
pbkdf2.register((password, salt, iterations, keylen, algo) => plain(pbkdf2Sync(password, salt, iterations, keylen, algo)));
