// Share in-flight reads through body parsing; completed reads never survive an edit.
const pending = new Map();
export function managementQuery(action, parameters = {}) {
  const query = new URLSearchParams(Object.entries(parameters).filter(([, value]) => value !== undefined));
  const url = `/api/management/${action}${query.size ? `?${query}` : ''}`;
  if (!pending.has(url)) pending.set(url, fetch(url).then(async response => {
    const payload = await response.json();
    if (!response.ok || payload.ok === false) throw new Error(payload.error || `读取失败（HTTP ${response.status}）`);
    return payload;
  }).finally(() => pending.delete(url)));
  return pending.get(url);
}

export function debounceQuery(callback, delay = 200) {
  let timer;
  return (...args) => { clearTimeout(timer); timer = setTimeout(() => callback(...args), delay); };
}
