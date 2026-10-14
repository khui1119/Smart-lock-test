import assert from "node:assert/strict";

class Element {
  constructor(tag) { this.tagName = tag; this.children = []; this.listeners = {}; this.dataset = {}; this.attrs = {}; this.style = {}; this.classList = { add() {} }; this.value = ""; this.textContent = ""; this.hidden = false; this.disabled = false; }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; if (this.tagName === "select") this.value = nodes[0]?.value || ""; }
  addEventListener(type, callback) { (this.listeners[type] ||= []).push(callback); }
  setAttribute(key, value) { this.attrs[key] = value; }
  async fire(type, event = {}) { for (const callback of this.listeners[type] || []) await callback({ preventDefault() {}, ...event }); }
  dispatchEvent(event) { for (const callback of this.listeners[event.type] || []) callback(event); return true; }
  get options() { return this.children; }
  focus() { globalThis.document.activeElement = this; }
  getBoundingClientRect() { return { left: 20, top: 100, bottom: 136, width: 240 }; }
  contains(node) { return node === this || this.children.some((child) => child.contains?.(node)); }
  closest() { return null; }
}
globalThis.document = { documentElement: { clientHeight: 800, clientWidth: 1200 }, createElement: (tag) => new Element(tag) };
globalThis.window = { innerHeight: 800, innerWidth: 1200 };
globalThis.Event = class { constructor(type) { this.type = type; } };

const { createSearchableSelect } = await import("./searchable-protocol-select.mjs");
const select = new Element("select");
for (const [label, value] of [["配置功能 · 查询门状态", "cfg.read"], ["配置功能 · 设置门锁", "cfg.set"], ["电量 · 查询电量", "battery.read"]]) {
  const option = new Element("option"); option.textContent = label; option.value = value; select.append(option);
}
select.value = "cfg.read";
let changes = 0;
select.addEventListener("change", () => { changes += 1; });
const picker = createSearchableSelect(select, { label: "协议操作" });
const button = picker.element.children[1];
const panel = picker.element.children[2];
const search = panel.children[0];
const results = panel.children[1];
const empty = panel.children[2];

await button.fire("click");
assert.equal(panel.hidden, false);
assert.equal(search.value, "", "opening the list clears the prior query");
search.value = "设置门锁";
await search.fire("input");
assert.deepEqual(results.children.map((item) => item.dataset.searchSelectOption), ["cfg.set"]);
assert.equal(select.value, "cfg.read", "typing filters choices without changing the selected protocol operation");
assert.equal(changes, 0);
search.value = "no match";
await search.fire("input");
assert.equal(empty.hidden, false, "empty search results are explained");
search.value = "";
await search.fire("input");
assert.equal(results.children.length, 3, "clearing search restores every option");

search.value = "battery";
await search.fire("input");
await search.fire("keydown", { key: "Escape" });
assert.equal(panel.hidden, true);
assert.equal(select.value, "cfg.read", "Escape closes without changing the selection");
await button.fire("click");
assert.equal(search.value, "", "reopening clears search");
assert.equal(button.textContent, "配置功能 · 查询门状态", "reopening keeps the selected option visible");
search.value = "设置";
await search.fire("input");
await search.fire("keydown", { key: "ArrowDown" });
await search.fire("keydown", { key: "Enter" });
assert.equal(select.value, "cfg.set", "keyboard navigation and Enter choose the active option");
assert.equal(changes, 1, "only choosing an option dispatches the native change event");
assert.equal(panel.hidden, true);

await button.fire("click");
const battery = results.children.find((item) => item.dataset.searchSelectOption === "battery.read");
await battery.fire("click");
assert.equal(select.value, "battery.read", "click chooses an option");
assert.equal(changes, 2);
select.disabled = true;
picker.sync();
assert.equal(button.disabled, true, "native API disabled state reaches the visible control");
await button.fire("click");
assert.equal(panel.hidden, true, "disabled picker cannot open");
select.disabled = false;
picker.sync();
select.options[0].disabled = true;
picker.sync();
await button.fire("click");
assert.equal(results.children.some((item) => item.dataset.searchSelectOption === "cfg.read"), false, "disabled old association is preserved in the native select but not selectable");
const pendingChoice = results.children.find((item) => item.dataset.searchSelectOption === "cfg.set");
select.disabled = true;
picker.sync();
assert.equal(panel.hidden, true, "disabling a picker closes an already open menu");
await pendingChoice.fire("click");
assert.equal(select.value, "battery.read", "an API refresh cannot select an item from its formerly open menu");

select.disabled = false;
picker.sync();
picker.element.closest = () => ({ getBoundingClientRect: () => ({ top: 200, bottom: 300 }) });
button.getBoundingClientRect = () => ({ left: 20, top: 260, bottom: 296, width: 240 });
await button.fire("click");
assert.equal(panel.style.bottom, "540px", "a short dialog scroll viewport makes the menu open above its trigger");
assert.equal(Number.parseInt(panel.style.maxHeight, 10) <= 52, true, "menu height stays inside the available dialog scroll area");
console.log("searchable protocol select UI checks passed");
