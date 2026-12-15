import React from 'react';
import { useQuery } from '@tanstack/react-query';
import { Input } from '../../../components/primitives/Input/Input';
import { Button } from '../../../components/primitives/Button/Button';
import { LoadingState } from '../../../components/patterns/LoadingState/LoadingState';
import { ErrorState } from '../../../components/patterns/ErrorState/ErrorState';
import { useUpdateSettings } from '../../../api/hooks';
import { errorDetail } from '../../../api/client';
import { ensureTag, getPipelineTags, type PipelineTagStatus } from '../../../api/setup';
import entry from '../entry.module.css';

interface Role {
  setting: string;
  label: string;
  hint: string;
  suggestion: string;
  required: boolean;
}

const ROLES: Role[] = [
  {
    setting: 'PRE_TAG_ID',
    label: 'To read',
    hint: 'Give a document this tag in Paperless and Paperless AI reads it.',
    suggestion: 'ai-queue',
    required: true,
  },
  {
    setting: 'POST_TAG_ID',
    label: 'Read',
    hint: 'Added once a document has been read.',
    suggestion: 'ai-done',
    required: true,
  },
  {
    setting: 'ERROR_TAG_ID',
    label: 'Could not read (optional)',
    hint: 'Added when reading a document fails.',
    suggestion: 'ai-failed',
    required: false,
  },
];

function fieldId(setting: string): string {
  return `setup-tag-${setting.toLowerCase()}`;
}

function sameName(a: string, b: string): boolean {
  return a.trim().toLowerCase() === b.trim().toLowerCase();
}

/** What a row starts with: the tag Paperless already has, else a suggestion; nothing for a tag turned off. */
function startingName(role: Role, status: PipelineTagStatus | undefined): string {
  if (status?.exists === true && status.name !== null) return status.name;
  if (!role.required && status !== undefined && status.tag_id === null) return '';
  return role.suggestion;
}

function TagsForm({
  statuses,
  onDone,
  onSkip,
  onBack,
}: {
  statuses: PipelineTagStatus[];
  onDone: () => void;
  onSkip: () => void;
  onBack: () => void;
}): React.ReactElement {
  const statusOf = (setting: string) => statuses.find((status) => status.setting === setting);
  const [names, setNames] = React.useState<Record<string, string>>(() =>
    Object.fromEntries(ROLES.map((role) => [role.setting, startingName(role, statusOf(role.setting))])),
  );
  const [errors, setErrors] = React.useState<Record<string, string | undefined>>({});
  const [alert, setAlert] = React.useState<string | null>(null);
  const [working, setWorking] = React.useState(false);
  const [focusTarget, setFocusTarget] = React.useState<{ id: string } | null>(null);
  const save = useUpdateSettings();

  React.useEffect(() => {
    if (focusTarget !== null) document.getElementById(focusTarget.id)?.focus();
  }, [focusTarget]);

  function validate(): Record<string, string | undefined> {
    const found: Record<string, string | undefined> = {};
    ROLES.forEach((role, index) => {
      const name = names[role.setting] ?? '';
      if (role.required && name.trim() === '') {
        found[role.setting] = 'Enter a tag name.';
        return;
      }
      // One tag for two jobs would send each read document straight back to be read again.
      const clash = ROLES.slice(0, index).find((other) => name.trim() !== '' && sameName(names[other.setting] ?? '', name));
      if (clash !== undefined) found[role.setting] = `Use a different tag from “${clash.label}”.`;
    });
    return found;
  }

  async function handleSubmit(event: React.FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    const found = validate();
    setErrors(found);
    setAlert(null);
    const first = ROLES.find((role) => found[role.setting] !== undefined);
    if (first !== undefined) {
      setFocusTarget({ id: fieldId(first.setting) });
      return;
    }

    setWorking(true);
    try {
      const changes: Record<string, string> = {};
      for (const role of ROLES) {
        const name = (names[role.setting] ?? '').trim();
        const status = statusOf(role.setting);
        if (name === '' || (status?.exists === true && status.name !== null && sameName(status.name, name))) continue;
        const tag = await ensureTag(name);
        if (tag.id !== status?.tag_id) changes[role.setting] = String(tag.id);
      }
      if (Object.keys(changes).length > 0) await save.mutateAsync({ changes });
      onDone();
    } catch (e) {
      setWorking(false);
      setAlert(errorDetail(e, 'The tags could not be set. Try again, or skip this for now.'));
    }
  }

  return (
    <form onSubmit={(e) => void handleSubmit(e)} noValidate className={entry['form']}>
      <div className={entry['group']}>
        {ROLES.map((role) => {
          const status = statusOf(role.setting);
          const name = names[role.setting] ?? '';
          const known = status?.exists === true && status.name !== null && sameName(status.name, name);
          const hint = known ? `${role.hint} Paperless already has this tag.` : role.hint;
          return (
            <Input
              key={role.setting}
              id={fieldId(role.setting)}
              label={role.label}
              name={role.setting}
              value={name}
              autoComplete="off"
              autoCapitalize="none"
              autoCorrect="off"
              spellCheck={false}
              disabled={working}
              hint={hint}
              error={errors[role.setting]}
              onChange={(e) => setNames((current) => ({ ...current, [role.setting]: e.target.value }))}
            />
          );
        })}
        <p className={entry['note']}>
          Type a tag you already use, or a new name: a tag Paperless does not have yet is created.
        </p>
      </div>

      {alert !== null && (
        <p className={entry['alert']} role="alert">
          {alert}
        </p>
      )}

      <div className={entry['actions']}>
        <Button variant="ghost" size="large" disabled={working} onClick={onBack}>
          Back
        </Button>
        <Button variant="ghost" size="large" disabled={working} onClick={onSkip} className={entry['actions-end']}>
          Skip for now
        </Button>
        <Button type="submit" size="large" disabled={working}>
          {working ? 'Saving…' : 'Use these tags'}
        </Button>
      </div>
    </form>
  );
}

/** The fourth step, optional: the Paperless tags that queue a document for reading and mark how it went. */
export function TagsStep({
  onDone,
  onSkip,
  onBack,
}: {
  onDone: () => void;
  onSkip: () => void;
  onBack: () => void;
}): React.ReactElement {
  const tags = useQuery({ queryKey: ['setup', 'pipeline-tags'], queryFn: getPipelineTags, staleTime: 0, retry: false });
  return (
    <>
      <h1 className={entry['title']} tabIndex={-1}>
        Choose your tags
      </h1>
      <p className={entry['lede']}>
        Paperless AI reads the documents you tag in Paperless, then tags them again to say how it went.
      </p>
      {tags.isPending && <LoadingState label="Looking up your tags" />}
      {tags.isError && (
        <>
          <ErrorState
            message={errorDetail(tags.error, 'Paperless could not be reached to look up its tags.')}
            onRetry={() => void tags.refetch()}
            retrying={tags.isFetching}
          />
          <div className={entry['actions']}>
            <Button variant="ghost" size="large" onClick={onBack}>
              Back
            </Button>
            <Button variant="ghost" size="large" onClick={onSkip} className={entry['actions-end']}>
              Skip for now
            </Button>
          </div>
        </>
      )}
      {tags.data !== undefined && <TagsForm statuses={tags.data} onDone={onDone} onSkip={onSkip} onBack={onBack} />}
    </>
  );
}
