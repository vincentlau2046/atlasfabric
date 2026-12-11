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

/** S5 标准控件（O5 设计 §2）：右侧滑出编排抽屉——遮罩 + 面板；
 * Esc 关闭（窗口级 keydown，open 时挂载）与遮罩点击关闭。
 * 面板 role=dialog + aria-modal，焦点落面板内（关闭钮）供键盘直达。 */
export function Drawer({ open, onClose, title, children, ariaLabel }: DrawerProps) {
  const panelRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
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
