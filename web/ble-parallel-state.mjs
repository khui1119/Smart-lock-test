export const BLE_TERMINAL_STATES = new Set(["completed", "failed", "stopped"]);
export const isBleTerminal = (state) => BLE_TERMINAL_STATES.has(String(state || ""));
export function projectBleTask(task) { return { key: task.key, id: task.id, cursor: task.cursor || 0, transmittedCursor: task.transmittedCursor || 0, panel: task.panel?.id || task.panel || "", mode: task.mode || "single", type: task.type, port: task.port || "", ports: task.ports || [], baudrate: task.baudrate || 115200, target: task.target || "", state: task.state, log: String(task.log || "").slice(-24000) }; }
export function restoreBleTask(item, panel) { return { ...item, panel, active: false, record: null }; }
export function selectBleTask(tasks, panel, predicate = () => true) { return [...tasks].reverse().find((task) => task.panel === panel && predicate(task)) || null; }
