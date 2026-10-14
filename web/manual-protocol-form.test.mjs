import assert from "node:assert/strict";
import { addManualFeature, renderManualTransportForm } from "./manual-protocol-form.mjs";

class ManualFeatureRow {
  constructor() {
    this.dataset = {};
    this.request = { value: "" };
    this.response = { value: "" };
    const label = (text, textarea) => {
      const span = { tagName: "SPAN", textContent: text };
      const field = { tagName: "TEXTAREA", node: textarea };
      return { span, element: { children: [span, field], set textContent(value) { this.children = [{ tagName: "#text", textContent: value }]; } } };
    };
    this.requestLabel = label("发送 JSON", this.request);
    this.responseLabel = label("预期响应 JSON", this.response);
    this.mqttFields = { hidden: false };
    this.meaning = { hidden: false };
    this.remove = { addEventListener() {} };
  }
  cloneNode() { return new ManualFeatureRow(); }
  querySelector(selector) {
    return ({ "[data-manual-remove-feature]": this.remove, "[data-manual-label]": { value: "" },
      "[data-manual-request]": this.request, "[data-manual-response]": this.response })[selector];
  }
  querySelectorAll(selector) {
    return ({ "[data-manual-mqtt-feature]": [this.mqttFields], "[data-manual-request-label]": [this.requestLabel.span],
      "[data-manual-response-label]": [this.responseLabel.span], "[data-manual-result-meaning-field]": [this.meaning] })[selector] || [];
  }
  textareaCount() { return [this.requestLabel.element, this.responseLabel.element].flatMap((label) => label.children).filter((child) => child.tagName === "TEXTAREA").length; }
}

const container = {
  rows: [],
  append(row) { this.rows.push(row); },
  querySelectorAll(selector) { return this.rows.flatMap((row) => row.querySelectorAll(selector)); },
};
let id = 0;
const row = addManualFeature({ content: { firstElementChild: new ManualFeatureRow() } }, container, "mqtt", () => `id-${++id}`, () => {});
row.request.value = '{"command":"read"}';
row.response.value = '{"statusHex":"0x00"}';

for (const [transport, requestLabel, responseLabel, mqttHidden, meaningHidden] of [
  ["mqtt", "发送 JSON", "预期响应 JSON", false, false],
  ["ble", "BLE 命令 / 发送 JSON", "预期回复状态 / JSON", true, false],
  ["custom", "发送 JSON", "预期响应 JSON", true, true],
]) {
  renderManualTransportForm(container, transport);
  assert.equal(row.requestLabel.span.textContent, requestLabel);
  assert.equal(row.responseLabel.span.textContent, responseLabel);
  assert.equal(row.mqttFields.hidden, mqttHidden);
  assert.equal(row.meaning.hidden, meaningHidden);
  assert.equal(row.textareaCount(), 2, "rendering must preserve both JSON textareas");
  assert.equal(row.request.value, '{"command":"read"}', "rendering must preserve entered request JSON");
  assert.equal(row.response.value, '{"statusHex":"0x00"}', "rendering must preserve entered response JSON");
}
console.log("manual protocol form DOM checks passed");
