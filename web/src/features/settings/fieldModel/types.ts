/** Types for the Settings screen model: controls, fields, groups, sections and the draft. */

/**
 * A − / + numeric control. `step` defaults to 1; use a fraction like 0.01 for the [0, 1]
 * similarity-threshold fields.
 */
export interface NumberControl {
  kind: 'number';
  min: number;
  max?: number;
  step?: number;
  suffix?: string;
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

/**
 * `disabledWhenEmpty` names a config key that must be non-empty for this option to be
 * selectable; it locks "Ollama" until `OLLAMA_BASE_URL` is set.
 */
export interface SegmentedOptionModel {
  value: string;
  label: string;
  disabledWhenEmpty?: string;
}

/**
 * A dropdown. With `reasoningKey` set, a compact "Reasoning" `Segmented` over
 * `reasoningOptions` renders beneath it, so a model and its reasoning effort share one row.
 */
export interface SelectControl {
  kind: 'select';
  options: { value: string; label: string }[];
  reasoningKey?: string;
  /** Required when `reasoningKey` is set. */
  reasoningOptions?: { value: string; label: string }[];
}

/** A comma-separated text field whose value is a `string[]`. */
export interface ListControl {
  kind: 'list';
  /**
   * An ordered model list: while `providerKey`'s draft is `anthropic`, the catalogue's Claude
   * models can be picked from a dropdown (marking `step`'s default) as well as typed.
   */
  claudeModels?: { providerKey: string; step: 'ocr' | 'classify' };
}

/**
 * A dropdown over the provider catalogue's Claude models, plus a way to type any other model id.
 * `step` picks which default the dropdown marks. Until the catalogue loads it is a plain text box.
 */
export interface AnthropicModelControl {
  kind: 'anthropic-model';
  step: 'planner' | 'judge' | 'answer';
}

/** Every control kind except the conditional wrapper. */
export type ConcreteControl =
  | NumberControl
  | TextControl
  | SecretControl
  | ToggleControl
  | SegmentedControl
  | SelectControl
  | ListControl
  | AnthropicModelControl;

/**
 * A control whose concrete kind depends on another field's draft value: the `variants` entry for
 * the `on` key's value, else `fallback`.
 */
export interface ConditionalControl {
  kind: 'conditional';
  on: string;
  variants: Record<string, ConcreteControl>;
  fallback: ConcreteControl;
}

export type FieldControl = ConcreteControl | ConditionalControl;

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
  /**
   * Render only when another field's draft value matches (or is one of the listed values), e.g.
   * reasoning effort is hidden on Ollama: `{ key: 'OCR_PROVIDER', equals: ['openai', 'anthropic'] }`.
   */
  visibleWhen?: { key: string; equals: string | readonly string[] };
}

/** A titled card of fields within a section. */
export interface SettingsGroup {
  /** Used as a React key. */
  id: string;
  title: string;
  subtitle?: string;
  /** A warning shown at the top of the card, for a consequence that applies to all of it. */
  note?: string;
  fields: SettingsField[];
  /** Fields in a collapsed "Advanced" disclosure beneath the primary fields. */
  advanced?: SettingsField[];
}

/** One section of the Settings screen: a heading, a line under it, and its group cards. */
export interface SettingsSection {
  /** The section's anchor: `/settings#<id>` lands on it. */
  id: string;
  title: string;
  /** The line under the heading. */
  subtitle: string;
  groups: SettingsGroup[];
}

/**
 * One parsed config value. The backend sends strings; the screen parses each to its real type
 * for editing and serialises it back to save.
 */
export type ConfigValue = string | number | boolean | string[];

export type SettingsDraft = Record<string, ConfigValue>;
