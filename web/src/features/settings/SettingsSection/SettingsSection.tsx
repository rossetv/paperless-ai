import React from 'react';
import { Disclosure } from '../../../components/primitives/Disclosure/Disclosure';
import { SettingRow } from '../SettingRow/SettingRow';
import { SettingsGroup } from '../SettingsGroup/SettingsGroup';
import { FieldControl } from '../FieldControl/FieldControl';
import { AnthropicModelField } from './AnthropicModelField';
import { AnthropicModelListField } from './AnthropicModelListField';
import type { ProviderCatalogue } from '../../../api/types';
import { MODEL_KEY_BY_EFFORT_KEY, STEP_BY_PROVIDER_KEY } from '../providerSwitch';
import { claudeEffortOptions } from '../fieldModel';
import styles from './SettingsSection.module.css';
import type {
  ConcreteControl,
  ConfigValue,
  SettingsDraft,
  SettingsSection as SectionModel,
  SettingsField,
} from '../fieldModel';

/**
 * Resolve a `conditional` control to the concrete one selected by its `on` key's live value
 * (e.g. the embedding model is a dropdown for `openai`, free text for `ollama`).
 */
function resolveControl(
  control: SettingsField['control'],
  values: SettingsDraft,
): ConcreteControl {
  if (control.kind !== 'conditional') return control;
  const selector = values[control.on];
  const variant =
    typeof selector === 'string' ? control.variants[selector] : undefined;
  return variant ?? control.fallback;
}

/** The providers' keys for the steps that carry models and effort along with a provider switch. */
const STEP_PROVIDER_KEYS: ReadonlySet<string> = new Set(Object.keys(STEP_BY_PROVIDER_KEY));

export const CATALOGUE_FAILED_HINT = 'The provider list failed to load, so the provider cannot be switched. Reload to try again.';

/**
 * Grey out any segmented option whose `disabledWhenEmpty` key has no value.
 *
 * A step may not pick a provider whose connection is missing (the Settings API enforces the
 * same rule on save). Returns the same object when nothing is locked, preserving identity.
 */
function applySegmentedLocks(
  control: ConcreteControl,
  values: SettingsDraft,
): ConcreteControl {
  if (control.kind !== 'segmented') return control;
  let changed = false;
  const options = control.options.map((option) => {
    if (
      option.disabledWhenEmpty !== undefined &&
      String(values[option.disabledWhenEmpty] ?? '').trim() === ''
    ) {
      changed = true;
      return {
        ...option,
        disabled: true,
        title: 'Add the Ollama address to choose it',
      };
    }
    return option;
  });
  return changed ? { ...control, options } : control;
}

/**
 * A Claude step's effort offers only what its models can do. A saved "none" where no model can
 * turn thinking off runs at Low with thinking on, so it shows as Low.
 */
function claudeEffort(
  field: SettingsField,
  control: ConcreteControl,
  values: SettingsDraft,
): { control: ConcreteControl; value: ConfigValue | undefined } {
  const value = values[field.key];
  const modelKey = MODEL_KEY_BY_EFFORT_KEY[field.key];
  if (
    modelKey === undefined ||
    control.kind !== 'segmented' ||
    field.control.kind !== 'conditional' ||
    values[field.control.on] !== 'anthropic'
  ) {
    return { control, value };
  }
  const raw = values[modelKey];
  const models = Array.isArray(raw) ? raw : typeof raw === 'string' && raw.trim() !== '' ? [raw] : [];
  const options = claudeEffortOptions(models);
  const thinkingOff = options.some((option) => option.value === 'none');
  const showAsLow = !thinkingOff && typeof value === 'string' && value.toLowerCase() === 'none';
  return { control: { ...control, options }, value: showAsLow ? 'low' : value };
}

/**
 * A field with `visibleWhen` shows only when the referenced key matches (e.g. no reasoning effort
 * on Ollama).
 */
function isFieldVisible(field: SettingsField, values: SettingsDraft): boolean {
  if (field.visibleWhen === undefined) return true;
  const { key, equals } = field.visibleWhen;
  const current = values[key];
  return typeof current === 'string' && (typeof equals === 'string' ? current === equals : equals.includes(current));
}

export interface SettingsSectionProps {
  section: SectionModel;
  values: SettingsDraft;
  /** The server's `requires_reindex` keys; each is marked as re-indexing on save. */
  reindexKeys?: ReadonlySet<string>;
  /** Keys on their coded default; each is marked so, to tell it from an override. */
  defaultKeys?: ReadonlySet<string>;
  /** For a secret key the value is the new secret, or `null` when the user is not replacing it. */
  onChange: (key: string, value: ConfigValue | null) => void;
  /** The provider catalogue, which lists the Claude models; absent until it loads. */
  catalogue?: ProviderCatalogue;
  /** The catalogue request failed; the step provider controls stay locked and say why. */
  catalogueFailed?: boolean | undefined;
}

/**
 * Render one field as a `SettingRow` with the matching control inside. Exported so the
 * connections share the same label association and layout.
 */
export function FieldRow({
  field,
  values,
  reindexKeys,
  defaultKeys,
  onChange,
  catalogue,
  catalogueFailed = false,
}: {
  field: SettingsField;
  values: SettingsDraft;
  reindexKeys?: ReadonlySet<string>;
  defaultKeys?: ReadonlySet<string>;
  onChange: (key: string, value: ConfigValue | null) => void;
  catalogue?: ProviderCatalogue | undefined;
  catalogueFailed?: boolean | undefined;
}): React.ReactElement {
  const effort = claudeEffort(
    field,
    applySegmentedLocks(resolveControl(field.control, values), values),
    values,
  );
  let control = effort.control;
  // A step's provider switch rewrites its models from the catalogue, so it waits for it.
  const providerLocked =
    catalogue === undefined && control.kind === 'segmented' && STEP_PROVIDER_KEYS.has(field.key);
  if (providerLocked && control.kind === 'segmented') {
    control = {
      ...control,
      options: control.options.map((option) => ({
        ...option,
        disabled: true,
        title: catalogueFailed ? CATALOGUE_FAILED_HINT : 'Loading the provider list…',
      })),
    };
  }
  // Empty, the address for links is the Paperless address: shown as the hint of what is used.
  if (field.key === 'PAPERLESS_PUBLIC_URL' && control.kind === 'text' && typeof values['PAPERLESS_URL'] === 'string') {
    control = { ...control, placeholder: values['PAPERLESS_URL'] };
  }
  const resolvedField =
    control === field.control ? field : { ...field, control };

  // A single-element control can be focused from its label; a Segmented
  // group or a SecretField (multiple elements) cannot.
  const labellable = control.kind !== 'segmented' && control.kind !== 'secret';
  const controlId = labellable ? `setting-${field.key}` : undefined;
  const requiresReindex = reindexKeys?.has(field.key) ?? false;
  const isDefault = defaultKeys?.has(field.key) ?? false;

  const reasoningValue =
    control.kind === 'select' && control.reasoningKey !== undefined
      ? values[control.reasoningKey]
      : undefined;

  return (
    <SettingRow
      label={field.label}
      hint={providerLocked && catalogueFailed ? `${field.hint} ${CATALOGUE_FAILED_HINT}` : field.hint}
      controlId={controlId}
      isDefault={isDefault}
      requiresReindex={requiresReindex}
      inline={control.kind === 'toggle'}
    >
      {control.kind === 'anthropic-model' ? (
        <AnthropicModelField
          id={controlId ?? `setting-${field.key}`}
          label={field.label}
          value={typeof values[field.key] === 'string' ? String(values[field.key]) : ''}
          models={catalogue?.providers.anthropic.models ?? []}
          defaultModel={catalogue?.providers.anthropic.defaults[control.step].model}
          onChange={(next) => onChange(field.key, next)}
        />
      ) : control.kind === 'list' &&
        control.claudeModels !== undefined &&
        values[control.claudeModels.providerKey] === 'anthropic' ? (
        <AnthropicModelListField
          id={controlId ?? `setting-${field.key}`}
          label={field.label}
          value={Array.isArray(values[field.key]) ? (values[field.key] as string[]) : []}
          models={catalogue?.providers.anthropic.models ?? []}
          defaultModel={catalogue?.providers.anthropic.defaults[control.claudeModels.step].models[0]}
          onChange={(next) => onChange(field.key, next)}
        />
      ) : (
        <FieldControl
          field={resolvedField}
          value={effort.value}
          onChange={onChange}
          {...(controlId !== undefined ? { controlId } : {})}
          {...(reasoningValue !== undefined ? { reasoningValue } : {})}
        />
      )}
    </SettingRow>
  );
}

/**
 * One settings section: a heading and the line under it, then a card per group. A group's
 * `advanced` fields sit in a collapsed "Advanced · {n}" disclosure at the foot of its card.
 */
export function SettingsSection({
  section,
  values,
  reindexKeys,
  defaultKeys,
  onChange,
  catalogue,
  catalogueFailed,
}: SettingsSectionProps): React.ReactElement {
  const rowProps = {
    values,
    ...(reindexKeys !== undefined ? { reindexKeys } : {}),
    ...(defaultKeys !== undefined ? { defaultKeys } : {}),
    onChange,
    catalogue,
    catalogueFailed,
  };
  return (
    <SectionFrame id={section.id} title={section.title} subtitle={section.subtitle}>
      {section.groups.map((group) => {
        const primary = group.fields.filter((field) => isFieldVisible(field, values));
        const advanced = (group.advanced ?? []).filter((field) => isFieldVisible(field, values));
        return (
          <SettingsGroup key={group.id} title={group.title} subtitle={group.subtitle} note={group.note}>
            {primary.map((field) => (
              <FieldRow key={field.key} field={field} {...rowProps} />
            ))}
            {advanced.length > 0 && (
              <Disclosure summary={`Advanced · ${advanced.length}`} className={styles['advanced'] ?? ''}>
                {advanced.map((field) => (
                  <FieldRow key={field.key} field={field} {...rowProps} />
                ))}
              </Disclosure>
            )}
          </SettingsGroup>
        );
      })}
    </SectionFrame>
  );
}

/** A section of the screen: its anchor, its heading and the line under it. */
export function SectionFrame({
  id,
  title,
  subtitle,
  children,
}: {
  id: string;
  title: string;
  subtitle: string;
  children: React.ReactNode;
}): React.ReactElement {
  return (
    <section id={id} aria-labelledby={`${id}-title`} className={styles['section']}>
      <h2 id={`${id}-title`} className={styles['title']}>
        {title}
      </h2>
      <p className={styles['subtitle']}>{subtitle}</p>
      {children}
    </section>
  );
}
