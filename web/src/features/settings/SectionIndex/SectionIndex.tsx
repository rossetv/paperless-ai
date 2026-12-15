import React from 'react';
import { useNavigate } from 'react-router-dom';
import { cn } from '../../../lib/cn';
import { prefersReducedMotion } from '../../../lib/motion';
import styles from './SectionIndex.module.css';

export interface SectionIndexProps {
  sections: readonly { id: string; title: string }[];
}

/** The section being read: the last whose top has passed a line a little below the top bar. */
function useActiveSection(ids: readonly string[]): string | null {
  const [active, setActive] = React.useState<string | null>(null);
  React.useEffect(() => {
    const find = (): void => {
      const line = window.innerHeight * 0.3;
      let current: string | null = ids[0] ?? null;
      for (const id of ids) {
        const el = document.getElementById(id);
        if (el !== null && el.getBoundingClientRect().top <= line) current = id;
      }
      // The last sections can be too short to ever reach the line.
      const atEnd = window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 2;
      if (atEnd) current = ids.at(-1) ?? current;
      setActive(current);
    };
    find();
    window.addEventListener('scroll', find, { passive: true });
    window.addEventListener('resize', find);
    return () => {
      window.removeEventListener('scroll', find);
      window.removeEventListener('resize', find);
    };
  }, [ids]);
  return active;
}

/**
 * Links to each section of the page: a column in the right margin on a wide screen, a row that
 * scrolls sideways under the title otherwise. The section being read is marked.
 */
export function SectionIndex({ sections }: SectionIndexProps): React.ReactElement {
  const ids = React.useMemo(() => sections.map((section) => section.id), [sections]);
  const active = useActiveSection(ids);
  const navigate = useNavigate();
  const rowRef = React.useRef<HTMLElement>(null);

  // In the sideways row, keep the marked link in view without moving the page.
  React.useEffect(() => {
    const row = rowRef.current;
    const link = row?.querySelector<HTMLElement>('[aria-current="true"]');
    if (row == null || link == null || row.scrollWidth <= row.clientWidth) return;
    const left = link.offsetLeft - (row.clientWidth - link.offsetWidth) / 2;
    row.scrollTo({ left, behavior: prefersReducedMotion() ? 'auto' : 'smooth' });
  }, [active]);

  return (
    <nav ref={rowRef} aria-label="Settings sections" className={styles['index']}>
      {sections.map((section) => (
        <a
          key={section.id}
          href={`#${section.id}`}
          aria-current={active === section.id ? 'true' : undefined}
          className={cn(styles['link'], active === section.id && styles['on'])}
          onClick={(event) => {
            event.preventDefault();
            const target = document.getElementById(section.id);
            if (target === null) return;
            // scrollIntoView honours the section's scroll-margin, which clears the top bar.
            if (typeof target.scrollIntoView === 'function') {
              target.scrollIntoView({ block: 'start', behavior: prefersReducedMotion() ? 'auto' : 'smooth' });
            }
            navigate({ hash: section.id }, { replace: true, preventScrollReset: true });
          }}
        >
          {section.title}
        </a>
      ))}
    </nav>
  );
}
