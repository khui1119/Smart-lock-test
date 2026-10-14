export function createSearchableSelect(select, { label, placeholder = "搜索名称或 ID", onChange } = {}) {
  const root = document.createElement("div");
  root.className = "searchable-select";
  root.dataset.searchableSelect = "";
  const button = document.createElement("button");
  button.type = "button";
  button.className = "searchable-select-toggle";
  button.dataset.searchSelectToggle = "";
  button.setAttribute("aria-haspopup", "listbox");
  button.setAttribute("aria-expanded", "false");
  if (label) button.setAttribute("aria-label", label);
  const panel = document.createElement("div");
  panel.className = "searchable-select-panel";
  panel.hidden = true;
  const search = document.createElement("input");
  search.type = "search";
  search.className = "searchable-select-search";
  search.placeholder = placeholder;
  search.setAttribute("aria-label", `${label || "选项"}搜索`);
  search.dataset.searchSelectInput = "";
  const results = document.createElement("div");
  results.className = "searchable-select-results";
  results.setAttribute("role", "listbox");
  const empty = document.createElement("div");
  empty.className = "searchable-select-empty";
  empty.textContent = "没有匹配的选项";
  empty.hidden = true;
  empty.dataset.searchSelectEmpty = "";
  panel.append(search, results, empty);
  root.append(select, button, panel);
  select.hidden = true;
  select.classList?.add("searchable-select-native");

  let activeIndex = -1;
  let options = [];
  const close = (restoreFocus = false) => {
    panel.hidden = true;
    button.setAttribute("aria-expanded", "false");
    if (restoreFocus) button.focus();
  };
  const filteredOptions = () => {
    const query = search.value.trim().toLocaleLowerCase();
    return options.filter((option) => !option.disabled
      && `${option.textContent || ""} ${option.value || ""}`.toLocaleLowerCase().includes(query));
  };
  const render = () => {
    results.replaceChildren();
    const visible = filteredOptions();
    empty.hidden = visible.length > 0;
    activeIndex = visible.length ? Math.min(Math.max(activeIndex, 0), visible.length - 1) : -1;
    visible.forEach((option, index) => {
      const item = document.createElement("button");
      item.type = "button";
      item.className = "searchable-select-option";
      item.textContent = option.textContent || option.value;
      item.setAttribute("role", "option");
      item.setAttribute("aria-selected", String(option.value === select.value));
      item.dataset.searchSelectOption = option.value;
      if (index === activeIndex) item.dataset.active = "";
      item.addEventListener("click", () => choose(option.value));
      results.append(item);
    });
  };
  const sync = () => {
    options = [...select.options].map((option) => ({ value: option.value, textContent: option.textContent,
      disabled: option.disabled }));
    button.disabled = select.disabled;
    if (button.disabled && !panel.hidden) close();
    button.textContent = options.find((option) => option.value === select.value)?.textContent || select.options?.[0]?.textContent || "选择";
    render();
  };
  const choose = (value) => {
    if (select.disabled || button.disabled) return;
    const option = options.find((item) => item.value === value && !item.disabled);
    if (!option) return;
    select.value = value;
    select.dispatchEvent(new Event("change", { bubbles: true }));
    sync();
    search.value = "";
    close();
    if (root.isConnected) button.focus();
    else onChange?.();
  };
  const open = () => {
    if (button.disabled) return;
    search.value = "";
    activeIndex = -1;
    sync();
    const rect = button.getBoundingClientRect();
    const viewportHeight = window.innerHeight || document.documentElement.clientHeight;
    const viewportWidth = window.innerWidth || document.documentElement.clientWidth;
    const scrollBody = root.closest?.(".case-dialog-scroll");
    const scrollRect = scrollBody?.getBoundingClientRect();
    const topBound = Math.max(0, scrollRect?.top ?? 0);
    const bottomBound = Math.min(viewportHeight, scrollRect?.bottom ?? viewportHeight);
    const below = Math.max(0, bottomBound - rect.bottom);
    const above = Math.max(0, rect.top - topBound);
    const openAbove = below < Math.min(320, above);
    const available = openAbove ? above : below;
    panel.style.position = "fixed";
    panel.style.left = `${Math.max(8, Math.min(rect.left, viewportWidth - rect.width - 8))}px`;
    panel.style.width = `${Math.min(rect.width, viewportWidth - 16)}px`;
    panel.style.maxHeight = `${Math.max(0, Math.min(360, available - 8))}px`;
    panel.style.top = openAbove ? "auto" : `${rect.bottom}px`;
    panel.style.bottom = openAbove ? `${viewportHeight - rect.top}px` : "auto";
    panel.hidden = false;
    button.setAttribute("aria-expanded", "true");
    search.focus();
  };
  button.addEventListener("click", () => panel.hidden ? open() : close());
  search.addEventListener("input", () => { activeIndex = 0; render(); });
  search.addEventListener("keydown", (event) => {
    const visible = filteredOptions();
    if (event.key === "Escape") { event.preventDefault(); close(true); }
    else if (event.key === "ArrowDown" && visible.length) { event.preventDefault(); activeIndex = (activeIndex + 1) % visible.length; render(); }
    else if (event.key === "ArrowUp" && visible.length) { event.preventDefault(); activeIndex = activeIndex <= 0 ? visible.length - 1 : activeIndex - 1; render(); }
    else if (event.key === "Enter" && activeIndex >= 0 && visible[activeIndex]) { event.preventDefault(); choose(visible[activeIndex].value); }
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      results.children[activeIndex]?.scrollIntoView?.({ block: "nearest" });
    }
  });
  root.addEventListener("focusout", (event) => {
    if (!root.contains(event.relatedTarget)) close();
  });
  select.addEventListener("change", sync);
  sync();
  return { element: root, sync, open, close };
}
