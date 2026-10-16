import test from "node:test";
import assert from "node:assert/strict";
import { formatLogTime, timestampLogLines } from "./log-time.mjs";
import { appendBoundedText } from "./performance-log.mjs";
import { renderProtocolLog } from "./protocol-flow-format.mjs";

test("timestamps multiline output once and preserves receipt times", () => {
  const date = new Date(2026, 9, 16, 12, 34, 56, 7);
  assert.equal(formatLogTime(date), "12:34:56.007");
  const text = timestampLogLines("sent\r\nreply", date);
  assert.equal(text, "[12:34:56.007] sent\n[12:34:56.007] reply");
  assert.equal(timestampLogLines(text, new Date(2030, 0)), text);
  const accumulated = appendBoundedText(text, ["error\nreason"]);
  assert.ok(accumulated.startsWith(text + "\n"));
  assert.equal(accumulated.split("\n").length, 4);
  assert.ok(accumulated.split("\n").every(line => /^\[\d{2}:\d{2}:\d{2}\.\d{3}\] /.test(line)));
  assert.equal(formatLogTime("invalid"), "--:--:--.---");
});
test("MQTT/BLE and consistency logs timestamp every message line", () => {
  const element = () => ({ children: [], append(...nodes) { this.children.push(...nodes); }, replaceChildren() { this.children = []; } });
  globalThis.document = { createElement: element };
  const container = element();
  const entries = [{ time: new Date(2026, 9, 16, 12, 34, 56, 7), kind: "bad", message: "first\nsecond" }];
  renderProtocolLog(container, entries);
  assert.equal(container.children.length, 2);
  assert.deepEqual(container.children.map(row => row.children[0].textContent), ["[12:34:56.007]", "[12:34:56.007]"]);
  assert.deepEqual(container.children.map(row => row.children[2].textContent), ["first", "second"]);
  renderProtocolLog(container, entries);
  assert.equal(container.children[0].children[0].textContent, "[12:34:56.007]");
});
