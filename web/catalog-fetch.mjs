// Coalesce simultaneous reads only. Completed responses are never cached across edits.
const pending = new Map();
export function catalogFetch(url) {
  if (!pending.has(url)) {
    const request = fetch(url).finally(() => pending.delete(url));
    pending.set(url, request);
  }
  return pending.get(url).then(response => response.clone());
}
