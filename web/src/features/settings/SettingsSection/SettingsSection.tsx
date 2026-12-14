import React from 'react';
import { SettingsBlock } from '../../../components/primitives/SettingsBlock/SettingsBlock';
import { SettingsCard } from '../../../components/primitives/SettingsCard/SettingsCard';
import { Row } from '../../../components/primitives/Row/Row';
import { Disclosure } from '../../../components/primitives/Disclosure/Disclosure';
import { FieldControl } from '../FieldControl/FieldControl';
import { AnthropicModelField } from './AnthropicModelField';
import { AnthropicModelListField } from './AnthropicModelListField';
import type { ProviderCatalogue } from '../../../api/types';
import { MODEL_KEY_BY_EFFORT_KEY, STEP_BY_PROVIDER_KEY } from '../providerSwitch';
import { claudeEffortOptions } from '../fieldModel';
import { cn } from '../../../lib/cn';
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
        title: 'Configure Ollama under Connections to enable',
      };
    }
    return option;
  });
  return changed ? { ...control, options } : control;
}

/**
 * A Claude step's effort offers only what its models can do. A saved "none" on a model that
 * cannot turn thinking off runs at Low with thinking on, so it shows as Low.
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
  /** The server's `requires_reindex` keys; each gets an amber "Rebuilds the index on save" pill. */
  reindexKeys?: ReadonlySet<string>;
  /** Keys on their coded default; each gets a "default" badge to tell it from an override. */
  defaultKeys?: ReadonlySet<string>;
  /** For a secret key the value is the new secret, or `null` when the user is not replacing it. */
  onChange: (key: string, value: ConfigValue | null) => void;
  /** The provider catalogue, which lists the Claude models; absent until it loads. */
  catalogue?: ProviderCatalogue;
  /** The catalogue request failed; the step provider controls stay locked and say why. */
  catalogueFailed?: boolean | undefined;
  /** Group id to a node rendered in that group's card-header actions slot. */
  groupActions?: Record<string, React.ReactNode>;
}

/**
 * Render one field as a `Row` with the matching `FieldControl` inside.
 *
 * Exported so other settings panels (e.g. `ConnectionsPanel`) share the same label association
 * and control-column layout.
 */
export function FieldRow({
  field,
  values,
  reindexKeys,
  defaultKeys,
  onChange,
  catalogue,
  catalogueFailed = false,
  last,
}: {
  field: SettingsField;
  values: SettingsDraft;
  reindexKeys?: ReadonlySet<string>;
  defaultKeys?: ReadonlySet<string>;
  onChange: (key: string, value: ConfigValue | null) => void;
  catalogue?: ProviderCatalogue | undefined;
  catalogueFailed?: boolean | undefined;
  last: boolean;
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
    <Row
      label={field.label}
      hint={providerLocked && catalogueFailed ? `${field.hint} ${CATALOGUE_FAILED_HINT}` : field.hint}
      env={field.key}
      {...(controlId !== undefined ? { controlId } : {})}
      className={cn(styles['field'])}
      last={last}
      isDefault={isDefault}
      requiresReindex={requiresReindex}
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
    </Row>
  );
}

/**
 * One settings section: a `SettingsBlock` with a `SettingsCard` per group. A group's `advanced`
 * fields go in a collapsed "Advanced · {n}" `Disclosure` below the primary fields.
 */
export function SettingsSection({
  section,
  values,
  reindexKeys,
  defaultKeys,
  onChange,
  catalogue,
  catalogueFailed,
  groupActions,
}: SettingsSectionProps): React.ReactElement {
  return (
    <SettingsBlock
      id={section.id}
      title={section.title}
      subtitle={section.subtitle}
    >
      {section.groups.map((group) => {
        // Filter hidden rows before the "last row" divider maths so the divider lands on the last
        // visible row.
        const advancedFields = (group.advanced ?? []).filter((field) =>
          isFieldVisible(field, values),
        );
        const hasAdvanced = advancedFields.length > 0;
        // When advanced fields follow, the last primary row keeps its divider: the disclosure is
        // below it.
        const primaryFields = group.fields.filter((field) =>
          isFieldVisible(field, values),
        );

        return (
          <SettingsCard
            key={group.id}
            title={group.title}
            {...(group.subtitle !== undefined ? { subtitle: group.subtitle } : {})}
            {...(groupActions?.[group.id] !== undefined ? { headerActions: groupActions[group.id] } : {})}
          >
            {primaryFields.map((field, index) => (
              <FieldRow
                key={field.key}
                field={field}
                values={values}
                {...(reindexKeys !== undefined ? { reindexKeys } : {})}
                {...(defaultKeys !== undefined ? { defaultKeys } : {})}
                onChange={onChange}
                catalogue={catalogue}
                catalogueFailed={catalogueFailed}
                last={index === primaryFields.length - 1 && !hasAdvanced}
              />
            ))}
            {hasAdvanced && (
              <Disclosure summary={`Advanced · ${advancedFields.length}`}>
                {advancedFields.map((field, index) => (
                  <FieldRow
                    key={field.key}
                    field={field}
                    values={values}
                    {...(reindexKeys !== undefined ? { reindexKeys } : {})}
                    {...(defaultKeys !== undefined ? { defaultKeys } : {})}
                    onChange={onChange}
                    last={index === advancedFields.length - 1}
                  />
                ))}
              </Disclosure>
            )}
          </SettingsCard>
        );
      })}
    </SettingsBlock>
  );
}
