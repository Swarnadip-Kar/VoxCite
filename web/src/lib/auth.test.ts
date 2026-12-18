import test from "node:test";
import assert from "node:assert/strict";
import { createHash, scryptSync } from "node:crypto";
import { signAdminToken, verifyAdminPassword, verifyAdminToken } from "./auth.ts";

test("verifyAdminPassword accepts SHA-256 hex and scrypt hashes", () => {
  const pw = "correct-horse-battery";
  const shaHex = createHash("sha256").update(pw, "utf8").digest("hex");
  assert.equal(verifyAdminPassword(pw, shaHex), true);
  assert.equal(verifyAdminPassword("wrong-password", shaHex), false);

  const salt = "0011223344556677";
  const derived = scryptSync(pw, salt, 32).toString("hex");
  const scryptHash = `scrypt:${salt}:${derived}`;
  assert.equal(verifyAdminPassword(pw, scryptHash), true);
  assert.equal(verifyAdminPassword("wrong-password", scryptHash), false);
});

test("signAdminToken and verifyAdminToken validate signature and secret", () => {
  const secret = "test-cookie-secret-123456";
  const token = signAdminToken(secret);
  assert.equal(verifyAdminToken(token, secret), true);
  assert.equal(verifyAdminToken(token, "wrong-cookie-secret-12345"), false);
  assert.equal(verifyAdminToken(`${token}tamper`, secret), false);
});
