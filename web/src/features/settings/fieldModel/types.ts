/** Types for the Settings model: controls, fields, groups, pages and the draft. */

/**
 * A − / + numeric control. `step` defaults to 1; use a fraction like 0.01 for the [0, 1]
 * similarity-threshold fields. The server refuses a save outside [min, max] too.
 */
export interface NumberControl {
  kind: 'number';
  min: number;
  max: number;
  step?: number;
  suffix?: string;
}

/** A unit a duration can be shown and typed in. */
export type DurationUnit = 'seconds' | 'minutes' | 'hours' | 'days';

/**
 * A length of time, stored and saved in whole seconds, shown and typed as a number of `units`
 * ("7 days"). `min` and `max` are in seconds.
 */
export interface DurationControl {
  kind: 'duration';
  min: number;
  max: number;
  /** The units offered, smallest first. */
  units: readonly DurationUnit[];
}

export interface TextControl {
  kind: 'text';
  mono?: boolean;
  placeholder?: string;
}

export interface SecretControl {
  kind: 'secret';
}

export interface ToggleControl {
  kind: 'toggle';
}

export interface SegmentedControl {
  kind: 'segmented';
  options: SegmentedOptionModel[];
}

export interface SegmentedOptionModel {
  value: string;
  label: string;
}

/** A dropdown of whole-number choices; `fallback` is shown while the setting is unset. */
export interface SelectControl {
  kind: 'select';
  options: { value: number; label: string }[];
  fallback: number;
}

/** A comma-separated text field whose value is a `string[]`. */
export interface ListControl {
  kind: 'list';
}

/** A Paperless tag, picked by name; the value is its ID, 0 for none. */
export interface TagControl {
  kind: 'tag';
}

export type FieldControl =
  | TagControl
  | NumberControl
  | DurationControl
  | TextControl
  | SecretControl
  | ToggleControl
  | SegmentedControl
  | SelectControl
  | ListControl;

/** One editable configuration field. */
export interface SettingsField {
  /** A `Settings`-dataclass field name. */
  key: string;
  label: string;
  hint: string;
  control: FieldControl;
  /**
   * The screen masks the value and sends the key back only when changed. A `secret` control
   * always also has `secret: true`.
   */
  secret?: boolean;
}

/** A titled card of fields within a page. */
export interface SettingsGroup {
  /** Used as a React key. */
  id: string;
  /** Without one, the card holds only its "More" fields. */
  title?: string;
  subtitle?: string;
  /** A warning shown at the top of the card, for a consequence that applies to all of it. */
  note?: string;
  fields: SettingsField[];
  /** Fields in a collapsed "More" disclosure beneath the primary fields. */
  advanced?: SettingsField[];
}

/** A job the AI does; each has its own provider and model, chosen on the AI page. */
export type Job = 'ocr' | 'classify' | 'answer' | 'index';

/** The pages that edit settings, and share one set of unsaved edits. */
export type FieldPageId = 'paperless' | 'ai' | 'reading' | 'sorting' | 'search' | 'system';

/** One settings page: its route, its heading and the cards of fields it holds. */
export interface SettingsPageModel {
  id: FieldPageId;
  path: string;
  title: string;
  /** The line under the heading. */
  lede: string;
  /** The jobs whose models the page names at its top, each changed on the AI page. */
  jobs?: readonly Job[];
  groups: SettingsGroup[];
}

/**
 * One parsed config value. The backend sends strings; the screen parses each to its real type
 * for editing and serialises it back to save.
 */
export type ConfigValue = string | number | boolean | string[];

export type SettingsDraft = Record<string, ConfigValue>;
