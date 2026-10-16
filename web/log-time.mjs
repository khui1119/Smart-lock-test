// Local display time; existing prefixes keep their original receipt time.
export function formatLogTime(value = new Date()) {
  const date = value instanceof Date ? value : new Date(value);
  if (!Number.isFinite(date.getTime())) return "--:--:--.---";
  const pad = (number, size = 2) => String(number).padStart(size, "0");
  return `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}.${pad(date.getMilliseconds(), 3)}`;
}
export function timestampLogLines(text, time = new Date()) {
  const stamp = `[${formatLogTime(time)}]`;
  return String(text ?? "").replaceAll("\r", "").split("\n")
    .map(line => /^\[\d{2}:\d{2}:\d{2}(?:\.\d{3})?\] /.test(line) ? line : `${stamp} ${line}`).join("\n");
}
