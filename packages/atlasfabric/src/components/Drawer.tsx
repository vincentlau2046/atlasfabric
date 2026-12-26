import { useEffect, useRef, type ReactNode } from "react";

export interface DrawerProps {
  /** 开关受控：open=false 不渲染（无挂载残留） */
  open: boolean;
  onClose: () => void;
  title?: ReactNode;
  children: ReactNode;
  /** aria-label 兜底（无 title 时可访问名） */
  ariaLabel?: string;
}

const FOCUSABLE = [
  "a[href]", "button:not([disabled])", "input:not([disabled])",
  "select:not([disabled])", "textarea:not([disabled])",
  '[tabindex]:not([tabindex="-1"])',
].join(",");

/** S5 标准控件（O5 设计 §2）：右侧滑出编排抽屉——遮罩 + 面板。
 * 键盘契约四项（Q10 T3 / 0.1.45 工单 39cc，F11 收口——组件层单点全站受益）：
 *   ① 初始焦点：open 时落面板首个可聚焦元素（无则面板本身）；
 *   ② Tab/Shift+Tab 面板内循环（首尾回绕，焦点不逃逸到遮罩后页面）；
 *   ③ Esc 关闭（窗口级 keydown，open 时挂载）；
 *   ④ 关闭后焦点恢复打开前触发元素（open 翻转沿登记 document.activeElement）。
 * 另保留遮罩点击关闭；面板 role=dialog + aria-modal。 */
export function Drawer({ open, onClose, title, children, ariaLabel }: DrawerProps) {
  const panelRef = useRef<HTMLElement | null>(null);
  const restoreRef = useRef<HTMLElement | null>(null);

  // ④ 打开沿登记触发元素；关闭沿恢复焦点。恢复放 **effect cleanup**——
  // 调用方常见形态是条件卸载（{open && <Drawer/>}），整树移除时 [open]
  // 翻沿分支不执行，cleanup 是两条关闭路径（翻沿/卸载）的公共汇（W1 AC-21）。
  useEffect(() => {
    if (!open) return;
    const prev =
      document.activeElement instanceof HTMLElement ? document.activeElement : null;
    return () => {
      restoreRef.current = null;
      if (prev && document.contains(prev)) {
        prev.focus();
      }
    };
  }, [open]);

  // ① 初始焦点 + ② Tab 循环 + ③ Esc。
  useEffect(() => {
    if (!open) return;
    const panel = panelRef.current;
    if (!panel) return;
    // 不做 offsetParent 可见性过滤（jsdom 无布局恒 null）；open=false 即整树
    // 卸载，面板内不存在 display:none 面（调用方内容随 open 挂载）。
    const focusables = () =>
      Array.from(panel.querySelectorAll<HTMLElement>(FOCUSABLE));
    // ① 初始焦点：首个可聚焦（缺省=关闭钮），否则面板本身接住键盘。
    const first = focusables()[0];
    if (first) {
      first.focus();
    } else {
      panel.setAttribute("tabindex", "-1");
      panel.focus();
    }
    const onKey = (e: KeyboardEvent) => {
      // A native confirmation dialog can be opened above this drawer.
      const activeDialog = document.activeElement?.closest("dialog[open]");
      if (activeDialog && !panel.contains(activeDialog)) return;
      if (e.key === "Escape") {
        e.stopPropagation();
        onClose();
        return;
      }
      if (e.key !== "Tab") return;
      // ② Tab/Shift+Tab 面板内循环（首尾回绕）。
      const items = focusables();
      if (items.length === 0) return;
      const idx = items.indexOf(document.activeElement as HTMLElement);
      e.preventDefault();
      let next: HTMLElement;
      if (idx === -1) {
        next = items[0];
      } else if (e.shiftKey) {
        next = items[(idx - 1 + items.length) % items.length];
      } else {
        next = items[(idx + 1) % items.length];
      }
      next.focus();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div className="af-drawer" data-testid="af-drawer">
      <div
        className="af-drawer__overlay"
        onClick={onClose}
        aria-hidden="true"
      />
      <section
        ref={panelRef}
        className="af-drawer__panel"
        role="dialog"
        aria-modal="true"
        aria-label={ariaLabel ?? (typeof title === "string" ? title : undefined)}
      >
        <header className="af-drawer__head">
          <h3 className="af-drawer__title">{title}</h3>
          <button
            type="button"
            className="af-drawer__close"
            onClick={onClose}
            aria-label="关闭抽屉"
            data-testid="af-drawer-close"
          >
            ×
          </button>
        </header>
        <div className="af-drawer__body">{children}</div>
      </section>
    </div>
  );
}
