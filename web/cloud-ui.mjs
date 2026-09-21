const byId = (id) => document.getElementById(id);
const form = byId("loginForm");
const button = byId("loginButton");
const message = byId("message");

function showError(text = "") { message.textContent = text; }
function setBusy(busy) {
  button.disabled = busy;
  button.textContent = busy ? "正在登录…" : "登录";
  form.setAttribute("aria-busy", String(busy));
}
async function request(path, body) {
  const response = await fetch(path, body === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Smartlock-Request": "1" },
    body: JSON.stringify(body),
  });
  const result = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(result.error || "暂时无法连接平台，请稍后重试");
  return result;
}

byId("togglePassword").addEventListener("click", (event) => {
  const password = byId("password");
  const visible = password.type === "text";
  password.type = visible ? "password" : "text";
  event.currentTarget.textContent = visible ? "显示" : "隐藏";
  event.currentTarget.setAttribute("aria-label", visible ? "显示密码" : "隐藏密码");
  event.currentTarget.setAttribute("aria-pressed", String(!visible));
});

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  showError();
  const username = byId("username").value.trim();
  const password = byId("password").value;
  if (!username || !password) {
    showError("请输入用户名和密码");
    (!username ? byId("username") : byId("password")).focus();
    return;
  }
  setBusy(true);
  try {
    await request("/cloud/login", { username, password });
    location.replace("/platform");
  } catch (error) {
    showError(error.message || "登录失败，请重试");
    byId("password").select();
  } finally { setBusy(false); }
});

try {
  await request("/cloud/status");
  location.replace("/platform");
} catch (error) {
  if (!String(error.message).includes("请先登录")) showError(error.message);
}
