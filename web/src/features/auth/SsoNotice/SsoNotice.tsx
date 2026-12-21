import React from 'react';
import { Brand } from '../../../components/primitives/Brand/Brand';
import { Button } from '../../../components/primitives/Button/Button';
import entry from '../entry.module.css';

/** What the server's 401 from `me` says is wrong under single sign-on. */
export type SsoProblem = 'sso_not_set_up' | 'sso_no_users' | undefined;

/**
 * Shown instead of the sign-in page when single sign-on is on but the person
 * cannot be let in. Signing out goes to Cloudflare's logout, since going back
 * to a login page would only sign them straight in again.
 */
export function SsoNotice({
  problem,
  logoutUrl,
}: {
  problem: SsoProblem;
  logoutUrl: string | null;
}): React.ReactElement {
  let title = 'Not signed in';
  let body = 'Sign in through Cloudflare Access, then reload.';
  let action = (
    <Button size="large" className={entry['wide']} onClick={() => window.location.reload()}>
      Reload
    </Button>
  );
  if (problem === 'sso_not_set_up') {
    title = "This Google account isn't set up";
    body =
      "You're signed in to Cloudflare, but no paperless-ai user has this email. Ask an admin to add your email to your user, then reload.";
    action = (
      <Button
        size="large"
        className={entry['wide']}
        onClick={() => {
          if (logoutUrl !== null) window.location.href = logoutUrl;
        }}
      >
        Sign out
      </Button>
    );
  } else if (problem === 'sso_no_users') {
    title = 'No users yet';
    body =
      'Single sign-on needs at least one user. Start paperless-ai once without the Cloudflare Access settings, create the first admin with your Google email, then turn single sign-on back on.';
    action = <></>;
  }

  return (
    <div className={entry['screen']}>
      <div className={entry['top']}>
        <Brand />
      </div>
      <div className={entry['column']}>
        <h1 className={entry['title']}>{title}</h1>
        <p className={entry['lede']}>{body}</p>
        <div className={entry['form']}>{action}</div>
      </div>
    </div>
  );
}
