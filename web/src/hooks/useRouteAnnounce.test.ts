import { pageName } from './useRouteAnnounce';

describe('pageName', () => {
  it.each([
    ['/', 'Ask'],
    ['/library', 'Library'],
    ['/library/document/12', 'Document'],
    ['/document/12', 'Document'],
    ['/settings', 'Overview'],
    ['/settings/paperless', 'Paperless'],
    ['/settings/ai', 'AI'],
    ['/settings/reading', 'Reading scans'],
    ['/settings/sorting', 'Sorting and tagging'],
    ['/settings/search', 'Search and answers'],
    ['/settings/system', 'System'],
    ['/settings/keys', 'API keys'],
    ['/settings/account', 'Account'],
    ['/login', 'Sign in'],
  ])('names %s', (path, name) => {
    expect(pageName(path)).toBe(name);
  });

  it('has no name for an unknown path', () => {
    expect(pageName('/nope')).toBeUndefined();
  });
});
