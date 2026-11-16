// One writer for the shared catalog revision; repeated clicks retain the latest intent.
export function createDangerousSaveQueue({ load, save, changed, settled }) {
  const pending = new Map();
  let revision = -1, confirmed = {}, running = null;
  const keyOf = ({ modelId, transport, caseId }) => JSON.stringify([modelId, transport, caseId]);
  function publish() {
    changed({ ...confirmed, ...Object.fromEntries([...pending].map(([key, item]) => [key, item.value])) }, new Set(pending.keys()), revision);
  }
  function accept(snapshot) {
    if (Number.isInteger(snapshot.revision) && snapshot.revision >= revision) {
      revision = snapshot.revision;
      confirmed = { ...snapshot.dangerousCases };
    }
    publish();
  }
  async function drain() {
    const failures = [];
    while (pending.size) {
      const [key, item] = pending.entries().next().value;
      const value = item.value;
      try {
        for (let attempt = 0; ; attempt++) {
          accept(await load());
          try {
            accept(await save({ ...item.identity, dangerous: value, revision }));
            break;
          } catch (error) {
            if (attempt >= 2 || !error.message.includes('已被其他页面修改')) throw error;
          }
        }
        if (item.value === value) pending.delete(key);
      } catch (error) {
        // A lost response may still have saved. Re-read instead of blindly inverting the checkbox.
        let reconciled = false;
        try {
          const snapshot = await load();
          reconciled = snapshot.revision >= revision;
          accept(snapshot);
        } catch { /* Keep the last confirmed state if offline. */ }
        if (item.value === value) {
          pending.delete(key);
          if (!(key in confirmed)) confirmed[key] = item.previous;
          if (!reconciled || confirmed[key] !== value) failures.push(`${item.identity.caseId}：${error.message}`);
        }
      }
      publish();
    }
    settled(failures);
  }
  function set(identity, value, previous) {
    const key = keyOf(identity);
    const item = pending.get(key);
    if (item) item.value = value;
    else pending.set(key, { identity: { ...identity }, value, previous });
    publish();
    if (!running) running = Promise.resolve().then(drain).finally(() => { running = null; });
    return running;
  }
  return { set, accept, keyOf, pending: key => pending.has(key) };
}
