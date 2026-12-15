import React from 'react';
import { Input } from '../../../components/primitives/Input/Input';
import { Button } from '../../../components/primitives/Button/Button';
import { Unauthenticated } from '../../../api/client';
import { getReadiness } from '../../../api/readiness';
import entry from '../entry.module.css';

export interface TokenStepProps {
  initialToken: string;
  /** Set when a later step found the token no longer accepted. */
  rejected: boolean;
  onVerified: (token: string) => void;
}

const REJECTED = 'That token does not match. Copy it again from the server log: it changes each time the server restarts.';

function focusField(): void {
  document.getElementById('setup-token')?.focus();
}

/** The first step: the setup token from the server log proves this is the owner's server. */
export function TokenStep({ initialToken, rejected, onVerified }: TokenStepProps): React.ReactElement {
  const [token, setToken] = React.useState(initialToken);
  const [error, setError] = React.useState<string | undefined>(rejected ? REJECTED : undefined);
  const [checking, setChecking] = React.useState(false);
  // Counts refusals, so focus returns to the field after each one, once it is enabled again.
  const [refusals, setRefusals] = React.useState(rejected ? 1 : 0);

  React.useEffect(() => {
    if (refusals > 0) focusField();
  }, [refusals]);

  async function handleSubmit(event: React.FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    const value = token.trim();
    if (value === '') {
      setError('Enter the setup token from the server log.');
      setRefusals((n) => n + 1);
      return;
    }
    setError(undefined);
    setChecking(true);
    try {
      // The checklist is the one call that takes the token without using it up.
      await getReadiness(value);
      onVerified(value);
    } catch (e) {
      setChecking(false);
      setError(e instanceof Unauthenticated ? REJECTED : 'Could not check the token. Try again.');
      setRefusals((n) => n + 1);
    }
  }

  return (
    <>
      <h1 className={entry['title']} tabIndex={-1}>
        Set up Paperless AI
      </h1>
      <p className={entry['lede']}>
        A few short steps: your account, your Paperless and AI connections, then the tags Paperless AI works with.
      </p>
      <form onSubmit={(e) => void handleSubmit(e)} noValidate className={entry['form']}>
        <div className={entry['group']}>
          <Input
            id="setup-token"
            label="Setup token"
            name="token"
            value={token}
            autoComplete="off"
            autoCapitalize="none"
            autoCorrect="off"
            spellCheck={false}
            disabled={checking}
            error={error}
            onChange={(e) => setToken(e.target.value)}
          />
          <p className={entry['note']}>
            The server prints it to its log when it starts. Look for the line that begins{' '}
            <span className={entry['code']}>SETUP TOKEN</span>.
          </p>
        </div>
        <div className={entry['actions']}>
          <Button type="submit" size="large" disabled={checking} className={entry['actions-end']}>
            {checking ? 'Checking…' : 'Continue'}
          </Button>
        </div>
      </form>
    </>
  );
}
