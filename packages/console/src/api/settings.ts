/** 设置页端点类型化客户端（P2 槽位5；契约源 = InferFabric api-spec/openapi.yaml
 * 「授权设置」段）。授权状态/开关复用 security.ts（/admin/security/status、
 * /admin/security/enable）。密码只进 login / console-password / keys-password
 * 三个请求体——绝不进 GET、URL、存储。改密两跳：login（当前密码换会话 +
 * CSRF）→ password（X-CSRF-Token 头）。 */
import { apiFetch } from "./client";
import type { components } from "./schema";

export type ConsolePasswordResponse = components["schemas"]["ConsolePasswordResponse"];
export type KeysLoginResponse = components["schemas"]["KeysLoginResponse"];
export type KeysPasswordResponse = components["schemas"]["KeysPasswordResponse"];
export type CacheToggleResponse = components["schemas"]["CacheToggleResponse"];
export type AutoSwitchToggleResponse = components["schemas"]["AutoSwitchToggleResponse"];

/** 首次网页设密（本机零凭证，issue #47）。已设口令 → 409。 */
export function setConsolePassword(newPassword: string) {
  return apiFetch<ConsolePasswordResponse>("/admin/security/console-password", {
    method: "POST",
    json: { new_password: newPassword },
  }).then(({ data }) => data);
}

/** 控制台会话登录第一跳：{password} → {csrf, expires_in} + 会话 cookie。 */
export function consoleLogin(password: string) {
  return apiFetch<KeysLoginResponse>("/admin/keys/login", {
    method: "POST",
    json: { password },
  }).then(({ data }) => data);
}

/** 会话改密第二跳：X-CSRF-Token 头 + 新旧密码；改毕既有会话失效。 */
export function changeConsolePassword(currentPassword: string, newPassword: string, csrf: string) {
  return apiFetch<KeysPasswordResponse>("/admin/keys/password", {
    method: "POST",
    headers: { "X-CSRF-Token": csrf },
    json: { current_password: currentPassword, new_password: newPassword },
  }).then(({ data }) => data);
}

/** 响应缓存开关（即时生效）→ 切换后的新状态。 */
export function toggleCache() {
  return apiFetch<CacheToggleResponse>("/admin/cache/toggle", { method: "POST" })
    .then(({ data }) => data);
}

/** 自动切换开关（立即生效，无需重启）→ 新状态 + 来源 + env 锁定提示。 */
export function toggleAutoSwitch() {
  return apiFetch<AutoSwitchToggleResponse>("/admin/auto-switch/toggle", { method: "POST" })
    .then(({ data }) => data);
}
