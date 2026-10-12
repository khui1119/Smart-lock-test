import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { decodeWhitelistRequest as decode, encodeWhitelistRequest as encode, parseWhitelistTimestamp, whitelistTimestampLabel } from "./ble-whitelist-editor.mjs";

const dataHex = "000000000000000000000080700020FD00000000000000000000000000000002000006${testPassword.period.hex}0454657374";
const original = { commandHex: "0x10", dataHex, extra: { preserved: [1, null] } };
const decoded = decode(original);
assert.ok(decoded);
assert.equal(decoded.fields.username, "Test");
assert.deepEqual(decoded.fields.periods[0], [28800, 64800]);
assert.equal(decoded.fields.cycle, 2);
assert.equal(decoded.fields.role, "period");
assert.deepEqual(encode(decoded, {}), original);
assert.equal(encode(decoded, { periods: [[33300, 64800], [0, 0], [0, 0]] }).dataHex, dataHex.replace("807000", "148200"));
assert.equal(encode(decoded, { username: "用户" }).dataHex, dataHex.replace("0454657374", "06E794A8E688B7"));
const literal = encode(decoded, { credentialKind: "custom", credentialValue: "654321" });
assert.equal(literal.dataHex, dataHex.replace("${testPassword.period.hex}", "363534333231"));
assert.equal(decode(literal).fields.credentialValue, "654321");
assert.deepEqual(original, { commandHex: "0x10", dataHex, extra: { preserved: [1, null] } });

const replace = { commandHex: "0x18", dataHex: "06${testPassword.primary.hex}" + dataHex.replace("period.hex", "replaced.hex") };
assert.equal(decode(replace).fields.oldRole, "primary");
assert.equal(decode(replace).fields.role, "replaced");
assert.deepEqual(encode(decode(replace), {}), replace);
const changedOld = encode(decode(replace), { oldCredentialKind: "custom", oldCredentialValue: "123" });
assert.ok(changedOld.dataHex.startsWith("03313233"));
assert.equal(decode(changedOld).fields.username, "Test");
assert.equal(decode(changedOld).fields.role, "replaced");
assert.equal(decode(changedOld).fields.oldCredentialValue, "123");
for (const [commandHex, hex] of [["0x11", "0006${testPassword.primary.hex}"], ["0x13", "07000006${testPassword.primary.hex}"]]) {
  const request = { commandHex, dataHex: hex };
  assert.ok(decode(request));
  assert.deepEqual(encode(decode(request), {}), request);
  assert.equal(decode(encode(decode(request), { credentialKind: "custom", credentialValue: "123456" })).fields.credentialValue, "123456");
}
const spaced = { commandHex: "0x12", dataHex: literal.dataHex.toLowerCase().replace(/(..)/g, "$1 "), extra: ["kept"] };
assert.deepEqual(encode(decode(spaced), {}), spaced);
assert.equal(decode({ commandHex: "0x13", dataHex: "0000FF00" }).fields.credentialType, 255);
for (const request of [null, { commandHex: "0x14", dataHex }, { commandHex: "0x10", dataHex: dataHex + "FF" },
  { commandHex: "0x10", dataHex: dataHex.replace("period.hex", "unknown.hex") },
  { commandHex: "0x10", dataHex: dataHex.replace("06${", "05${") },
  { commandHex: "0x10", dataHex: dataHex.replace("0454657374", "01FF") },
  { commandHex: "0x10", dataHex: dataHex.replace("807000", "FFFFFF") }]) assert.equal(decode(request), null);
for (const changes of [{ count: -1 }, { weekdays: 256 }, { source: 0.5 }, { cycle: "" },
  { username: "中".repeat(86) }, { credentialValue: "a".repeat(256), credentialKind: "custom" },
  { credentialKind: "runtime", role: "unknown" }]) assert.throws(() => encode(decoded, changes));
assert.equal(whitelistTimestampLabel(0), "");
assert.equal(parseWhitelistTimestamp(""), 0);
assert.equal(parseWhitelistTimestamp("2024-01-01T00:00"), 1704067200);
assert.equal(whitelistTimestampLabel(1704067200), "2024-01-01 00:00:00");
for (const date of ["2024-02-31 00:00:00", "2024-01-01 25:00:00", "1969-12-31 23:59:59", "bad"]) assert.throws(() => parseWhitelistTimestamp(date));

if (process.argv.includes("--fixtures")) {
  const fixtures = JSON.parse(readFileSync(0, "utf8"));
  for (const fixture of fixtures) {
    const model = decode(fixture.request);
    assert.ok(model, fixture.id);
    assert.deepEqual(encode(model, {}), fixture.request, fixture.id + " no-op");
    if (fixture.changes) assert.deepEqual(encode(model, fixture.changes), fixture.expected, fixture.id + " Python builder comparison");
  }
  console.log(`Python builder fixtures: ${fixtures.length}`);
}
console.log("BLE whitelist editor tests passed");
