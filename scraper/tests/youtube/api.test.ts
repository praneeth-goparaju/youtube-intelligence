/** The real client library against a local server that answers like YouTube. */
import { createServer, type Server } from 'node:http';
import type { AddressInfo } from 'node:net';
import { google } from 'googleapis';
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('../../src/config.js', () => ({
  config: {
    scraper: { maxRetries: 3, retryDelayMs: 1, apiTimeoutMs: 2000, quotaWarningThreshold: 500, apiDelayMs: 0 },
    quota: { dailyLimit: 10000 },
    youtube: { apiKey: 'FAKEKEY_1234' },
  },
}));
vi.mock('../../src/utils/logger.js', () => ({ logger: new Proxy({}, { get: () => () => undefined }) }));

import { getChannelDetails } from '../../src/youtube/channels.js';
import {
  addQuotaUsage, getQuotaRemaining, getQuotaUsed, isQuotaLow, QuotaExhaustedError, setQuotaUsed,
} from '../../src/youtube/client.js';
import { resolveChannelUrl } from '../../src/youtube/resolver.js';
import { getPlaylistVideos, getShortVideoIds, getVideoDetails } from '../../src/youtube/videos.js';

type Answer = { status?: number; body: unknown };
let server: Server;
let answer: (path: string, query: URLSearchParams) => Answer;
let requests: Array<{ path: string; query: URLSearchParams }> = [];
const apiError = (status: number, reason: string): Answer =>
  ({ status, body: { error: { code: status, message: `The request failed: ${reason}`, errors: [{ domain: 'youtube', reason }] } } });

beforeAll(async () => {
  server = createServer((req, res) => {
    const url = new URL(req.url!, 'http://localhost');
    const path = url.pathname.split('/').at(-1)!;
    requests.push({ path, query: url.searchParams });
    const { status = 200, body } = answer(path, url.searchParams);
    res.writeHead(status, { 'content-type': 'application/json' }).end(JSON.stringify(body));
  });
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
});
afterAll(() => new Promise((resolve) => server.close(resolve)));
beforeEach(() => {
  google.options({ rootUrl: `http://127.0.0.1:${(server.address() as AddressInfo).port}` });
  requests = [];
  setQuotaUsed(0);
});
afterEach(() => vi.useRealTimers());

const failure = (promise: Promise<unknown>) => promise.then(() => { throw new Error('should fail'); }, (error: Error) => error);

describe('YouTube requests', () => {
  it('never shows the API key in an error', async () => {
    google.options({ rootUrl: 'http://127.0.0.1:1' });
    for (const call of [
      () => getVideoDetails(['a']), () => getPlaylistVideos('UUa'), () => getChannelDetails('UCa'),
      () => resolveChannelUrl('https://youtube.com/@name'), () => resolveChannelUrl('https://youtube.com/user/name'),
      () => resolveChannelUrl('https://youtube.com/c/name'),
    ]) {
      const error = await failure(call());
      expect(error.message).toMatch(/127\.0\.0\.1:1|ECONNREFUSED/);
      expect(`${error.message} ${error.stack} ${JSON.stringify(error)}`).not.toContain('FAKEKEY');
    }
  });

  it.each(['quotaExceeded', 'dailyLimitExceeded'])('stops at once when YouTube answers %s', async (reason) => {
    answer = () => apiError(403, reason);
    for (const call of [() => getVideoDetails(['a']), () => getPlaylistVideos('UUa'), () => getChannelDetails('UCa'), () => resolveChannelUrl('https://youtube.com/c/name')]) {
      requests = [];
      expect(await failure(call())).toBeInstanceOf(QuotaExhaustedError);
      expect(requests).toHaveLength(1);
    }
    expect(getQuotaRemaining()).toBe(0);
  });

  it.each([[503, 'backendError'], [429, 'rateLimitExceeded'], [403, 'rateLimitExceeded']])('tries again after %i %s', async (status, reason) => {
    answer = () => requests.length < 3 ? apiError(status, reason) : { body: { items: [{ id: 'a' }] } };
    expect(await getVideoDetails(['a'])).toEqual([{ id: 'a' }]);
    expect(requests).toHaveLength(3);
    expect(getQuotaUsed()).toBe(1);
  });

  it.each([[400, 'badRequest'], [403, 'forbidden'], [404, 'playlistNotFound']])('does not repeat a request that failed with %i %s', async (status, reason) => {
    answer = () => apiError(status, reason);
    expect((await failure(getPlaylistVideos('UUa'))).message).toContain(reason);
    expect(requests).toHaveLength(1);
  });
});

describe('resolveChannelUrl', () => {
  it('never takes another channel when the lookup of a /c/ address fails', async () => {
    answer = (path) => path === 'search' ? { body: { items: [{ snippet: { channelId: 'UCwrong' } }] } } : apiError(503, 'backendError');
    expect((await failure(resolveChannelUrl('https://youtube.com/c/Foo'))).message).toContain('backendError');
    expect(requests.map((request) => request.path)).not.toContain('search');
  });

  it('says what to enter when a /c/ address has no matching handle', async () => {
    answer = (path) => ({ body: { items: path === 'search' ? [{ snippet: { channelId: 'UCwrong' } }] : [] } });
    expect((await failure(resolveChannelUrl('https://youtube.com/c/Foo'))).message).toMatch(/\/c\/Foo.*@handle.*\/channel\//s);
    expect(getQuotaUsed()).toBe(1);
  });

  it('asks YouTube for the readable form of an encoded handle', async () => {
    answer = () => ({ body: { items: [{ id: 'UCtelugu' }] } });
    const handle = 'వంటలు';
    expect(await resolveChannelUrl(`https://www.youtube.com/@${encodeURIComponent(handle)}/videos`)).toMatchObject({ channelId: 'UCtelugu' });
    expect(requests[0].query.get('forHandle')).toBe(handle);
  });
});

describe('getShortVideoIds', () => {
  const page = (ids: string[], nextPageToken?: string) => ({ body: { items: ids.map((videoId) => ({ snippet: { resourceId: { videoId } } })), nextPageToken } });

  it('reads the Shorts playlist only as far as it contains the wanted videos', async () => {
    const pages: Record<string, Answer> = { first: page(['s1', 's2'], 'second'), second: page(['s3'], 'third'), third: page(['old'], 'fourth') };
    answer = (_path, query) => pages[query.get('pageToken') ?? 'first'];
    expect([...await getShortVideoIds('UCabc', ['s1', 'long', 's3'])]).toEqual(['s1', 's3']);
    expect(requests.map((request) => request.query.get('playlistId'))).toEqual(['UUSHabc', 'UUSHabc', 'UUSHabc']);
  });

  it('knows no Shorts when the channel has no such playlist', async () => {
    answer = () => apiError(404, 'playlistNotFound');
    expect((await getShortVideoIds('UCabc', ['a'])).size).toBe(0);
  });

  it('fails when YouTube cannot be asked, so that Shorts are not stored as normal videos', async () => {
    answer = () => apiError(503, 'backendError');
    expect((await failure(getShortVideoIds('UCabc', ['a']))).message).toContain('backendError');
  });
});

describe('quota counter', () => {
  it('starts again at midnight Pacific time', () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-01-15T07:59:00Z')); // 23:59 on 14 January in Los Angeles
    setQuotaUsed(9600);
    expect(isQuotaLow()).toBe(true);
    vi.setSystemTime(new Date('2026-01-15T08:01:00Z'));
    expect(isQuotaLow()).toBe(false);
    addQuotaUsage(1);
    expect(getQuotaUsed()).toBe(1);
  });
});
