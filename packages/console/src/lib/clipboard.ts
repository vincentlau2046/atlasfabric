// Q10 T2（0.1.45 工单 39cc，F07 收口）：剪贴板统一口——真实粘贴板写入 +
// 回退链，verdict 驱动 UI，**绝不假报「已复制」**。
//
// 三态语义：
//   { ok: true, via: "clipboard" }     navigator.clipboard.writeText 成功；
//   { ok: true, via: "exec-command" }  clipboard 缺失/拒绝 → 隐藏 textarea +
//                                      execCommand("copy") 回退成功；
//   { ok: false, manual: true }        两路皆不可用 → 调用方展开只读选中
//                                      文本框引导手动 Ctrl+C。
// 全站复制点一律走本口（新增复制点禁止直连 navigator.clipboard）。

export type CopyVerdict =
  | { ok: true; via: "clipboard" | "exec-command" }
  | { ok: false; manual: true };

export async function copyTextWithFallback(text: string): Promise<CopyVerdict> {
  const nav = typeof navigator !== "undefined" ? navigator : undefined;
  // 路径 1：异步剪贴板（安全上下文；权限拒绝/文档失焦以 reject 呈现）
  if (nav?.clipboard?.writeText) {
    try {
      await nav.clipboard.writeText(text);
      return { ok: true, via: "clipboard" };
    } catch {
      /* 落回退——不向上抛（调用方只认 verdict） */
    }
  }
  // 路径 2：隐藏 textarea + execCommand（非安全上下文/旧内核）
  try {
    if (typeof document !== "undefined" && document.execCommand) {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.setAttribute("readonly", "");
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      try {
        ta.setSelectionRange(0, text.length);
      } catch { /* 极旧内核无 setSelectionRange——select() 已覆盖单行 */ }
      const ok = document.execCommand("copy");
      ta.remove();
      if (ok) return { ok: true, via: "exec-command" };
    }
  } catch {
    /* 落手动 */
  }
  return { ok: false, manual: true };
}
