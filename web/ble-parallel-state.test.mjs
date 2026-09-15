import assert from "node:assert/strict";
import { isBleTerminal, projectBleTask, selectBleTask } from "./ble-parallel-state.mjs";

const a = { key: "a", id: "s-a", state: "running", mode: "concurrency", ports: ["COM3", "COM4"], baudrate: 230400, log: "a-1\na-2" };
const b = { key: "b", id: "s-b", state: "completed", log: "b-done", record: { testType: "stress" } };
const restored = new Map(JSON.parse(JSON.stringify([projectBleTask(a), projectBleTask(b)])).map((item) => [item.key, item]));
assert.equal(restored.get("a").log, "a-1\na-2");
assert.equal(restored.get("b").state, "completed");
restored.get("a").state = "stopped";
assert.equal(restored.get("b").state, "completed");
assert.equal(restored.get("a").id, "s-a");
assert.equal(projectBleTask(a).key, "a");
assert.equal(projectBleTask(a).mode, "concurrency");
assert.deepEqual(projectBleTask(a).ports, ["COM3", "COM4"]);
assert.equal(projectBleTask(a).baudrate, 230400);
assert.equal("record" in projectBleTask(b), false);
assert.equal(isBleTerminal("completed"), true);
assert.equal(selectBleTask([{ ...a, panel: "p" }, { ...b, panel: "p" }], "p").key, "b");
console.log("BLE parallel task state checks passed");
