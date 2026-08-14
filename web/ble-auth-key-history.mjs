import { readBleAuthKeyHistory, writeBleAuthKeyHistory } from "./persistence.mjs";

export function createBleAuthKeyHistory({ input, history, toggle }) {
  function render() {
    history.innerHTML = "";
    readBleAuthKeyHistory().forEach((value) => {
      const item = document.createElement("div");
      item.className = "ble-auth-key-history-item";
      const select = document.createElement("button");
      select.type = "button";
      select.className = "ble-auth-key-history-select";
      select.dataset.authKey = value;
      select.textContent = value;
      select.title = "选择此认证秘钥";
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "ble-auth-key-history-remove";
      remove.dataset.authKey = value;
      remove.setAttribute("aria-label", "删除此认证秘钥历史");
      remove.title = "删除此认证秘钥历史";
      remove.textContent = "×";
      item.append(select, remove);
      history.append(item);
    });
  }

  function hide() {
    history.classList.add("hidden");
    toggle?.setAttribute("aria-expanded", "false");
  }

  function remember() {
    const value = input.value.trim();
    if (!value) return;
    writeBleAuthKeyHistory([value, ...readBleAuthKeyHistory().filter((item) => item !== value)]);
    render();
  }

  function show() {
    render();
    if (history.childElementCount > 0) {
      history.classList.remove("hidden");
      toggle?.setAttribute("aria-expanded", "true");
    }
  }

  function toggleHistory() {
    if (history.classList.contains("hidden")) show();
    else hide();
  }

  function selectOrRemove(event) {
    const button = event.target.closest("button[data-auth-key]");
    if (!button) return;
    const value = String(button.dataset.authKey || "");
    if (button.classList.contains("ble-auth-key-history-remove")) {
      writeBleAuthKeyHistory(readBleAuthKeyHistory().filter((item) => item !== value));
      if (input.value.trim() === value) {
        input.value = "";
        input.dispatchEvent(new Event("change", { bubbles: true }));
      }
      render();
      if (history.childElementCount === 0) hide();
      return;
    }
    input.value = value;
    input.dispatchEvent(new Event("change", { bubbles: true }));
    hide();
  }

  return { hide, remember, render, selectOrRemove, show, toggleHistory };
}

export function bindBleAuthKeyHistory(fields) {
  const controller = createBleAuthKeyHistory(fields);
  fields.input.addEventListener("change", controller.remember);
  fields.toggle.addEventListener("click", controller.toggleHistory);
  fields.history.addEventListener("click", controller.selectOrRemove);
  const control = fields.history.closest(".ble-auth-key-control");
  document.addEventListener("click", (event) => {
    if (!control?.contains(event.target)) controller.hide();
  });
  return controller;
}

const input = document.getElementById("bleAuthKey");
const history = document.getElementById("bleAuthKeyHistory");
const toggle = document.getElementById("bleAuthKeyHistoryToggle");
if (input && history && toggle) bindBleAuthKeyHistory({ input, history, toggle }).render();
