/** S5 主题系统（O5 设计 §2 / R-O5-5）：暖炭黑（dark，tokens.css :root 默认）
 * / 暖瓷白（light，[data-theme="light"] 语义层覆盖）双主题。
 * 持久化 = localStorage 'theme'；应用 = document.documentElement.dataset.theme。
 * 绝无全局平台切换按钮（宿主硬件感知自动，D-R5-5 同则）。 */

export type ThemeName = "dark" | "light";

const THEME_KEY = "theme";

/** 读存储主题；缺省/非法值回退 dark（不把任意字符串写上 dataset）。 */
export function readStoredTheme(): ThemeName {
  try {
    const v = window.localStorage.getItem(THEME_KEY);
    return v === "light" ? "light" : "dark";
  } catch {
    return "dark";  // 隐私窗/存储禁用：回退默认，不炸渲染
  }
}

/** 应用主题：写 dataset + 持久化（存储失败静默——会话内仍生效）。 */
export function applyTheme(theme: ThemeName): void {
  document.documentElement.dataset.theme = theme;
  try {
    window.localStorage.setItem(THEME_KEY, theme);
  } catch { /* 会话内主题仍生效 */ }
}

/** 切换（侧栏底部按钮）：返回新主题名。 */
export function toggleTheme(current: ThemeName): ThemeName {
  const next: ThemeName = current === "dark" ? "light" : "dark";
  applyTheme(next);
  return next;
}

/** 启动复位（main.tsx 渲染前调用，避免主题闪变）：只写 dataset，
 * 不动存储（读面语义）。 */
export function initTheme(): ThemeName {
  const theme = readStoredTheme();
  document.documentElement.dataset.theme = theme;
  return theme;
}
