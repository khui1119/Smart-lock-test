import { readBleAuthKeyHistory, writeBleAuthKeyHistory } from "./persistence.mjs";

export function createBleAuthKeyHistory({ input, history }) {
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

  function hide() { history.classList.add("hidden"); }

  function remember() {
    const value = input.value.trim();
    if (!value) return;
    writeBleAuthKeyHistory([value, ...readBleAuthKeyHistory().filter((item) => item !== value)]);
    render();
  }

  function show() {
    render();
    if (history.childElementCount > 0) history.classList.remove("hidden");
  }

  function selectOrRemove(event) {
    const button = event.target.closest("button[data-auth-key]");
    if (!button) return;
    const value = String(button.dataset.authKey || "");
    if (button.classList.contains("ble-auth-key-history-remove")) {
      writeBleAuthKeyHistory(readBleAuthKeyHistory().filter((item) => item !== value));
      if (input.value.trim() === value) input.value = "";
      render();
      if (history.childElementCount === 0) hide();
      return;
    }
    input.value = value;
    remember();
    hide();
  }

  return { hide, remember, render, selectOrRemove, show };
}

function bindBleAuthKeyHistory(fields) {
  const controller = createBleAuthKeyHistory(fields);
  fields.input.addEventListener("focus", controller.show);
  fields.input.addEventListener("change", controller.remember);
  fields.history.addEventListener("click", controller.selectOrRemove);
  document.addEventListener("click", (event) => {
    if (!event.target.closest(".ble-auth-key-control")) controller.hide();
  });
  return controller;
}

const input = document.getElementById("bleAuthKey");
const history = document.getElementById("bleAuthKeyHistory");
if (input && history) bindBleAuthKeyHistory({ input, history }).render();
