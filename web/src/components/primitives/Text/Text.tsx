import React from 'react';
import { cn } from '../../../lib/cn';
import styles from './Text.module.css';

/**
 * Typographic variant; each maps to one step of the type scale.
 * hero 40 (idle Ask), title 32 (page titles), card-title 24, body-large 20
 * (answers, read at length), sub-heading 17, body 15, caption 13, micro 12.
 */
export type TextVariant =
  | 'hero'
  | 'title'
  | 'card-title'
  | 'body-large'
  | 'sub-heading'
  | 'body'
  | 'body-emphasis'
  | 'caption'
  | 'caption-bold'
  | 'micro';

/** Colour tone — overrides the variant's default text colour role. */
export type TextTone = 'primary' | 'secondary' | 'tertiary';

/**
 * HTML element the text renders as. A closed set: running text is a `p`,
 * an inline run is a `span`, an emphasised inline run is `strong`/`em`, and a
 * machine-readable date is a `time`.
 */
export type TextElement = 'h1' | 'p' | 'span' | 'strong' | 'em' | 'time' | 'div';

export interface TextProps {
  /** Typographic variant — maps to the type scale. Defaults to 'body'. */
  variant?: TextVariant;
  /** HTML element to render. Defaults to 'p'. */
  as?: TextElement;
  /**
   * Colour tone. Omit to use the variant's default role (body → primary,
   * caption → secondary, micro → tertiary).
   */
  tone?: TextTone;
  /**
   * Machine-readable datetime — only meaningful when `as="time"`, where it
   * becomes the `dateTime` attribute so assistive tech can parse the date.
   */
  dateTime?: string;
  children: React.ReactNode;
  className?: string;
}

/** Maps a tone to its modifier class; the variant default needs no class. */
function toneClass(tone: TextTone | undefined): string | undefined {
  if (tone === 'secondary') return styles['tone-secondary'];
  if (tone === 'tertiary') return styles['tone-tertiary'];
  return undefined;
}

/**
 * Typography primitive: renders text at one step of the type scale, as a `p`,
 * inline run or `<time>` (via `as`), instead of relying on global element styles.
 */
export function Text({
  variant = 'body',
  as: Element = 'p',
  tone,
  dateTime,
  children,
  className,
}: TextProps): React.ReactElement {
  const classes = cn(styles['text'], styles[variant], toneClass(tone), className);

  // `dateTime` is only a valid attribute on <time>; spread it conditionally so
  // it never lands on a <p>/<span> under exactOptionalPropertyTypes.
  const timeProps =
    Element === 'time' && dateTime !== undefined ? { dateTime } : {};

  return (
    <Element className={classes} {...timeProps}>
      {children}
    </Element>
  );
}
