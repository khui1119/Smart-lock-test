// Keep legacy local-mode keys; cloud accounts/executors use independent browser storage.
export function scopedStorageKey(key) {
  const cloud = globalThis.SMARTLOCK_CLOUD;
  const scope = cloud ? cloud.scope : globalThis.SMARTLOCK_STORAGE_SCOPE;
  return scope ? `${scope}:${key}` : key;
}
