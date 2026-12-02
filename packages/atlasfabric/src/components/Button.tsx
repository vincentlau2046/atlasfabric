import type { ButtonHTMLAttributes } from "react";

export type ButtonVariant = "primary" | "ghost" | "danger";

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  /** primary=主操作（品牌铜 accent）· ghost=默认 · danger=破坏性（crit） */
  variant?: ButtonVariant;
}

/** F2 基础组件：按钮（BEM-lite，token 驱动——K5）。 */
export function Button({ variant = "ghost", className = "", type = "button", ...rest }: ButtonProps) {
  return <button type={type} className={`af-btn af-btn--${variant}${className ? ` ${className}` : ""}`} {...rest} />;
}
