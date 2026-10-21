import test from "node:test";
import assert from "node:assert/strict";
import { applyUpgradeConfiguration, upgradeRequestFields, renderUpgradeConfigReuse, setUpgradeConfigReader } from "./upgrade-config-reuse.mjs";

const config = { id: "0", label: "MQTT · 前锁", url: "https://example.test/lock_v2.bin", md5: "0123456789abcdef0123456789abcdef" };

test("copies only mapped current firmware parameters without changing commands, target or replies", () => {
  const request = { cmd: "upgrade", data: { type: 1, download: "old", digest: "old", keep: [1, false] } };
  const next = applyUpgradeConfiguration(request, config, { url: ["data", "download"], md5: ["data", "digest"] });
  assert.deepEqual(next, { cmd: "upgrade", data: { type: 1, download: config.url, digest: config.md5, keep: [1, false] } });
  assert.equal(request.data.download, "old");
  const ble = applyUpgradeConfiguration({ commandHex: "0xA4", file: { size: 0, md5: "", version: "" } },
    { size: 128, md5: config.md5, version: "2.0" }, { size: ["file", "size"], md5: ["file", "md5"], version: ["file", "version"] });
  assert.equal(ble.file.size, 128);
  assert.equal(typeof ble.file.size, "number");
  assert.equal(ble.file.version, "2.0");
  assert.equal(ble.commandHex, "0xA4");
});

test("rejects missing or invalid configuration, stale paths and ambiguous destinations atomically", () => {
  const request = { url: "old", md5: "old", size: 0 };
  for (const invalid of [undefined, { ...config, url: "" }, { ...config, url: "ftp://host/file" }, { ...config, md5: "oops" }]) {
    assert.throws(() => applyUpgradeConfiguration(request, invalid, { url: ["url"], md5: ["md5"] }));
    assert.deepEqual(request, { url: "old", md5: "old", size: 0 });
  }
  assert.throws(() => applyUpgradeConfiguration(request, config, {}), /请选择要填入/);
  assert.throws(() => applyUpgradeConfiguration(request, config, { url: ["missing"] }), /字段已变化/);
  assert.throws(() => applyUpgradeConfiguration(request, config, { url: ["url"], md5: ["url"] }), /同一个字段/);
  assert.throws(() => applyUpgradeConfiguration(request, { size: -1 }, { size: ["size"] }), /大小无效/);
  assert.throws(() => applyUpgradeConfiguration(null, config, { url: ["url"] }), /JSON 对象/);
  assert.deepEqual(upgradeRequestFields(JSON.parse('{"__proto__":{"url":"bad"},"rows":[{"md5":null}]}')).map(item => item.path), [["rows", "0", "md5"]]);
});

class Element {
  constructor(tag) { this.tagName = tag; this.children = []; this.listeners = {}; this.value = ""; }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren() { this.children = []; }
  setAttribute() {}
  addEventListener(name, callback) { this.listeners[name] = callback; }
}
globalThis.document = { createElement: tag => new Element(tag) };
const all = root => [root, ...root.children.flatMap(all)];

test("UI reads the latest configuration at fill time, preserves manual mappings and respects read-only", () => {
  let current = { ...config }, request = { url: "", md5: "" }, writes = 0, readOnly = false;
  setUpgradeConfigReader(transport => transport === "mqtt" ? [current] : []);
  const root = new Element("div");
  const group = renderUpgradeConfigReuse(root, { transport: "mqtt", readRequest: () => request,
    writeRequest: next => { request = next; writes++; }, isReadOnly: () => readOnly });
  group.open = true; group.listeners.toggle();
  const source = all(root).find(node => node.tagName === "select");
  source.value = "0"; source.listeners.change();
  current = { ...config, url: "https://example.test/new_v3.bin" };
  const apply = all(root).find(node => node.tagName === "button");
  apply.listeners.click();
  assert.equal(request.url, current.url); assert.equal(request.md5, config.md5); assert.equal(writes, 1);
  readOnly = true; apply.listeners.click(); assert.equal(writes, 1);
  readOnly = false; request = { renamed: "keep" }; apply.listeners.click(); assert.equal(writes, 1);
  assert.match(all(root).find(node => node.tagName === "p" && /字段已变化/.test(node.textContent))?.textContent, /字段已变化/);
  setUpgradeConfigReader(() => []); group.listeners.toggle();
  assert.ok(all(root).some(node => /请先在 MQTT/.test(node.textContent)));
});
