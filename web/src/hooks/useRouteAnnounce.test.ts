import { pageName } from './useRouteAnnounce';

describe('pageName', () => {
  it.each([
    ['/', 'Ask'],
    ['/library', 'Library'],
    ['/library/document/12', 'Document'],
    ['/document/12', 'Document'],
    ['/settings', 'Connections'],
    ['/settings/advanced', 'Advanced'],
    ['/settings/keys', 'API Keys'],
    ['/settings/account', 'Account'],
    ['/login', 'Sign in'],
  ])('names %s', (path, name) => {
    expect(pageName(path)).toBe(name);
  });

  it('has no name for an unknown path', () => {
    expect(pageName('/nope')).toBeUndefined();
  });
});
