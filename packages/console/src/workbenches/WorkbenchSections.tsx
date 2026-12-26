import type { ReactNode } from "react";

export function SectionLinks({ label, sections }: {
  label: string;
  sections: readonly { id: string; label: string }[];
}) {
  return (
    <nav className="wb-section-links" aria-label={label}>
      {sections.map(({ id, label: title }) => (
        <button key={id} type="button" className="af-btn" aria-controls={id}
          onClick={() => document.getElementById(id)?.focus()}>
          {title}
        </button>
      ))}
    </nav>
  );
}

export function WorkbenchSection({ id, title, children }: {
  id: string;
  title: string;
  children: ReactNode;
}) {
  return (
    <section className="wb-section" id={id} tabIndex={-1} aria-labelledby={`${id}-title`}>
      <h3 id={`${id}-title`} className="wb-section-title">{title}</h3>
      {children}
    </section>
  );
}
