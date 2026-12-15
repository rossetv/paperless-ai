import { cn } from '../../../lib/cn';
import styles from './Icon.module.css';

/** A circle as path data, so every glyph is one list of strokes. */
function ring(cx: number, cy: number, r: number): string {
  return `M${cx - r} ${cy}a${r} ${r} 0 1 0 ${2 * r} 0a${r} ${r} 0 1 0 ${-2 * r} 0`;
}

const SLIDERS = ['M4 8h8.5M17.5 8H20M4 16h2.5M11.5 16H20', ring(15, 8, 2.5), ring(9, 16, 2.5)];
const TAG = ['M4 12.2V5.5A1.5 1.5 0 0 1 5.5 4h6.7l7.8 7.8-8.2 8.2z', ring(8.5, 8.5, 1.2)];

/** Line glyphs on a 24-unit grid, drawn with a round 1.6 stroke in currentColor. */
const GLYPHS = {
  ask: ['M6.5 4.5h11A2.5 2.5 0 0 1 20 7v7a2.5 2.5 0 0 1-2.5 2.5h-6.3L7 19.8v-3.3h-.5A2.5 2.5 0 0 1 4 14V7a2.5 2.5 0 0 1 2.5-2.5z'],
  library: [
    'M5 4.5h2a1 1 0 0 1 1 1v13a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1v-13a1 1 0 0 1 1-1z',
    'M9 4.5h2a1 1 0 0 1 1 1v13a1 1 0 0 1-1 1H9a1 1 0 0 1-1-1v-13a1 1 0 0 1 1-1z',
    'M14.1 7.2l3.1-.8a1 1 0 0 1 1.2.7l2.9 11a1 1 0 0 1-.7 1.2l-3.1.8a1 1 0 0 1-1.2-.7l-2.9-11a1 1 0 0 1 .7-1.2z',
  ],
  admin: SLIDERS,
  settings: SLIDERS,
  gears: SLIDERS,
  search: [ring(11, 11, 6.5), 'M16 16l4 4'],
  close: ['M6.5 6.5l11 11M17.5 6.5l-11 11'],
  check: ['M5.5 12.5l4.2 4.2L18.5 7.5'],
  plus: ['M12 5.5v13M5.5 12h13'],
  'chevron-down': ['M7 10l5 5 5-5'],
  'chevron-up': ['M7 14l5-5 5 5'],
  'chevron-right': ['M10 7l5 5-5 5'],
  'chevron-left': ['M14.5 5.5L8 12l6.5 6.5'],
  'arrow-up': ['M12 19V5.5M6 11l6-6 6 6'],
  'arrow-down': ['M12 5v13.5M6 13l6 6 6-6'],
  sort: ['M8 5v14M4.5 15.5L8 19l3.5-3.5M16 19V5M12.5 8.5L16 5l3.5 3.5'],
  filter: ['M4 7.5h16M7 12h10M10 16.5h4'],
  document: ['M7 3.5h6.5l5 5V19a1.5 1.5 0 0 1-1.5 1.5H7A1.5 1.5 0 0 1 5.5 19V5A1.5 1.5 0 0 1 7 3.5z', 'M13.5 3.5v5h5M8.5 12.5h7M8.5 16h5'],
  'external-link': ['M14 4.5h5.5V10M19.5 4.5L11 13M17.5 13.5V17a2.5 2.5 0 0 1-2.5 2.5H7A2.5 2.5 0 0 1 4.5 17V9A2.5 2.5 0 0 1 7 6.5h3.5'],
  copy: ['M6.7 8h6.6a2.2 2.2 0 0 1 2.2 2.2v7.6a2.2 2.2 0 0 1-2.2 2.2H6.7a2.2 2.2 0 0 1-2.2-2.2v-7.6A2.2 2.2 0 0 1 6.7 8z', 'M8.5 8V6.2A2.2 2.2 0 0 1 10.7 4h6.6a2.2 2.2 0 0 1 2.2 2.2v7.6a2.2 2.2 0 0 1-2.2 2.2h-1.8'],
  edit: ['M11.5 5H7a2.5 2.5 0 0 0-2.5 2.5V17A2.5 2.5 0 0 0 7 19.5h9.5A2.5 2.5 0 0 0 19 17v-4.5', 'M17.3 3.7l3 3-7.8 7.8H9.5v-3z'],
  download: ['M12 4v11M7 10.5l5 5 5-5M5 19.5h14'],
  upload: ['M12 15V4M7 8.5l5-5 5 5M5 19.5h14'],
  trash: ['M5 7h14M10 4.5h4M7 7l.8 11.2a1.5 1.5 0 0 0 1.5 1.3h5.4a1.5 1.5 0 0 0 1.5-1.3L17 7'],
  more: ['M6 12h.01M12 12h.01M18 12h.01'],
  info: [ring(12, 12, 8.5), 'M12 11v5M12 8h.01'],
  warning: ['M10.3 5.2a2 2 0 0 1 3.4 0l7 12.1a2 2 0 0 1-1.7 3H5a2 2 0 0 1-1.7-3z', 'M12 10v4M12 16.8h.01'],
  tag: TAG,
  tags: TAG,
  link: ['M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1', 'M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1'],
  sparkle: ['M12 4.5c.6 3.9 3.6 6.9 7.5 7.5-3.9.6-6.9 3.6-7.5 7.5-.6-3.9-3.6-6.9-7.5-7.5 3.9-.6 6.9-3.6 7.5-7.5z'],
  waves: ['M4 9c2.7-2 5.3-2 8 0s5.3 2 8 0M4 15c2.7-2 5.3-2 8 0s5.3 2 8 0'],
  eye: ['M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z', ring(12, 12, 3)],
  'eye-off': ['M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z', ring(12, 12, 3), 'M4 4l16 16'],
  paragraph: ['M13 4.5v15M17 4.5v15M17 4.5h-7a4 4 0 0 0 0 8h3'],
  lightning: ['M13 3.5L5.5 13.5H12l-1 7 7.5-10H12z'],
  'list-lines': ['M9 7h11M9 12h11M9 17h11M4.5 7h.01M4.5 12h.01M4.5 17h.01'],
  grid: [
    'M6 4.5h3A1.5 1.5 0 0 1 10.5 6v3A1.5 1.5 0 0 1 9 10.5H6A1.5 1.5 0 0 1 4.5 9V6A1.5 1.5 0 0 1 6 4.5z',
    'M15 4.5h3A1.5 1.5 0 0 1 19.5 6v3a1.5 1.5 0 0 1-1.5 1.5h-3A1.5 1.5 0 0 1 13.5 9V6A1.5 1.5 0 0 1 15 4.5z',
    'M6 13.5h3a1.5 1.5 0 0 1 1.5 1.5v3A1.5 1.5 0 0 1 9 19.5H6A1.5 1.5 0 0 1 4.5 18v-3A1.5 1.5 0 0 1 6 13.5z',
    'M15 13.5h3a1.5 1.5 0 0 1 1.5 1.5v3a1.5 1.5 0 0 1-1.5 1.5h-3a1.5 1.5 0 0 1-1.5-1.5v-3a1.5 1.5 0 0 1 1.5-1.5z',
  ],
  user: [ring(12, 8.5, 3.5), 'M5 19.5a7 7 0 0 1 14 0'],
  users: [ring(9, 8.5, 3.2), 'M3.5 19a5.5 5.5 0 0 1 11 0M15.5 5.5a3 3 0 0 1 0 6M17 14.2a5.5 5.5 0 0 1 3.5 4.8'],
  key: [ring(8, 15.5, 3.5), 'M10.5 13l8-8M16 7.5l2.5 2.5'],
  index: ['M5 6c0-1.4 3.1-2.5 7-2.5s7 1.1 7 2.5-3.1 2.5-7 2.5S5 7.4 5 6z', 'M5 6v12c0 1.4 3.1 2.5 7 2.5s7-1.1 7-2.5V6M5 12c0 1.4 3.1 2.5 7 2.5s7-1.1 7-2.5'],
  'arrows-rotate': ['M19.5 12a7.5 7.5 0 1 1-2.2-5.3', 'M19.5 4.5v4h-4'],
  'sign-out': ['M14 4.5h3.5A1.5 1.5 0 0 1 19 6v12a1.5 1.5 0 0 1-1.5 1.5H14M10 8l-4 4 4 4M6 12h9'],
} satisfies Record<string, readonly string[]>;

export type IconName = keyof typeof GLYPHS;

export const ICON_NAMES = Object.keys(GLYPHS) as IconName[];

export type IconSize = 'small' | 'medium' | 'large' | 'xlarge';

export interface IconProps {
  name: IconName;
  /** small = 16 px, medium = 20 px (default), large = 24 px, xlarge = 32 px. */
  size?: IconSize;
  /** Accessible label. When set the icon gets role="img"; otherwise it is aria-hidden. */
  label?: string | undefined;
  className?: string | undefined;
}

/** A line icon from a closed set; decorative unless `label` is given. */
export function Icon({ name, size = 'medium', label, className }: IconProps): React.ReactElement {
  const accessibilityProps = label
    ? { role: 'img' as const, 'aria-label': label }
    : { 'aria-hidden': 'true' as const };

  return (
    <svg
      className={cn(styles['icon'], styles[size], className)}
      viewBox="0 0 24 24"
      focusable="false"
      data-icon={name}
      {...accessibilityProps}
    >
      {GLYPHS[name].map((d) => (
        <path key={d} d={d} />
      ))}
    </svg>
  );
}
