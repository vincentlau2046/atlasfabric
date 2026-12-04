import type { ReactNode } from "react";

export interface CardProps {
  title?: ReactNode;
  /** 卡片右上角操作区（渐进披露入口等） */
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
}

/** F2 基础组件：卡片壳（--radius-card 统一 10px，1px 边框零拟物阴影——设计系统原则）。 */
export function Card({ title, actions, children, className = "" }: CardProps) {
  return (
    <section className={`af-card${className ? ` ${className}` : ""}`}>
      {(title || actions) && (
        <header className="af-card__head">
          {title && <h3 className="af-card__title">{title}</h3>}
          {actions && <div className="af-card__actions">{actions}</div>}
        </header>
      )}
      <div className="af-card__body">{children}</div>
    </section>
  );
}
