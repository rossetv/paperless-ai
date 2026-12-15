import React from 'react';
import { Brand } from '../../../components/primitives/Brand/Brand';
import { Input } from '../../../components/primitives/Input/Input';
import { Button } from '../../../components/primitives/Button/Button';
import { Checkbox } from '../../../components/primitives/Checkbox/Checkbox';
import { useLogin } from '../../../api/hooks';
import { Unauthenticated, ApiError } from '../../../api/client';
import { validateUsername } from '../../../lib/credentials';
import { PasswordInput } from '../PasswordInput/PasswordInput';
import entry from '../entry.module.css';

/** User-facing copy for a login error; the raw message is internal and never shown. */
function loginErrorMessage(e: Error): string {
  if (e instanceof Unauthenticated) return 'Incorrect username or password.';
  if (e instanceof ApiError && e.status === 403) return 'This account is suspended.';
  if (e instanceof ApiError && e.status === 429) {
    return 'Too many attempts. Wait a while and try again later.';
  }
  return 'Sign-in failed. Please try again.';
}

/** Sign-in: the wordmark, then one short form in the middle of a calm screen. `useLogin` sets the session cookie. */
export function LoginScreen(): React.ReactElement {
  const [username, setUsername] = React.useState('');
  const [password, setPassword] = React.useState('');
  const [remember, setRemember] = React.useState(false);
  const [usernameError, setUsernameError] = React.useState<string | undefined>(undefined);
  const [passwordError, setPasswordError] = React.useState<string | undefined>(undefined);

  const login = useLogin();

  function handleSubmit(event: React.FormEvent<HTMLFormElement>): void {
    event.preventDefault();
    const uErr = validateUsername(username);
    // Only emptiness: accounts made under an older, shorter minimum must still sign in.
    const pErr = password === '' ? 'Enter your password.' : undefined;
    setUsernameError(uErr);
    setPasswordError(pErr);
    if (uErr !== undefined || pErr !== undefined) {
      // Drop the earlier server error so only the current one shows.
      login.reset();
      return;
    }
    login.mutate({ username, password, remember }, {});
  }

  // The fields are disabled while signing in, which drops focus to the page.
  React.useEffect(() => {
    if (login.isError) document.getElementById('login-password')?.focus();
  }, [login.isError]);

  const errorMessage =
    login.isError && login.error !== null ? loginErrorMessage(login.error) : null;

  return (
    <div className={entry['screen']}>
      <div className={entry['top']}>
        <Brand />
      </div>
      <div className={entry['column']}>
        <h1 className={entry['title']}>Sign in</h1>
        <p className={entry['lede']}>Use your Paperless AI account.</p>

        <form onSubmit={handleSubmit} noValidate className={entry['form']}>
          <div className={entry['group']}>
            <Input
              id="login-username"
              label="Username"
              name="username"
              value={username}
              autoComplete="username"
              autoCapitalize="none"
              autoCorrect="off"
              spellCheck={false}
              disabled={login.isPending}
              error={usernameError}
              onChange={(e) => setUsername(e.target.value)}
            />
            <PasswordInput
              id="login-password"
              label="Password"
              name="password"
              value={password}
              autoComplete="current-password"
              disabled={login.isPending}
              error={passwordError}
              onChange={(e) => setPassword(e.target.value)}
            />
            <Checkbox checked={remember} onChange={setRemember}>
              Keep me signed in on this device
            </Checkbox>
          </div>

          {errorMessage !== null && (
            <p className={entry['alert']} role="alert">
              {errorMessage}
            </p>
          )}

          <Button type="submit" size="large" disabled={login.isPending} className={entry['wide']}>
            {login.isPending ? 'Signing in…' : 'Sign in'}
          </Button>
        </form>
      </div>
    </div>
  );
}
