import { Unauthenticated, request } from './core';

function respond(status: number, body: string): void {
  vi.stubGlobal('fetch', vi.fn(async () => new Response(body, { status })));
}

afterEach(() => vi.unstubAllGlobals());

describe('request on a 401', () => {
  it('carries the error code of a JSON body', async () => {
    respond(401, '{"error":"sso_not_set_up"}');
    await expect(request('/x', {})).rejects.toMatchObject({ code: 'sso_not_set_up' });
  });

  it('still throws Unauthenticated, with no code, for a body that is not JSON', async () => {
    respond(401, 'nope');
    const error: unknown = await request('/x', {}).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(Unauthenticated);
    expect((error as Unauthenticated).code).toBeUndefined();
  });
});
