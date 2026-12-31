import { beforeEach, describe, expect, it, vi } from 'vitest';
import { readFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const state = vi.hoisted(() => ({
  documents: new Map<string, Record<string, unknown>>(),
  lowChecks: [] as boolean[],
  pages: [] as string[][],
  thumbnailRequests: [] as string[],
  failDetails: false,
  thumbnailFailureIds: new Set<string>(),
  thumbnailMissingIds: new Set<string>(),
  shortIds: new Set<string>(),
  hiddenLikes: false,
  quotaEndsAt: '',
  quotaEndsInDetails: false,
  detailRequests: 0,
  resolved: [] as string[],
  messages: [] as string[],
  config: { scraper: { batchSize: 50, apiDelayMs: 0, maxRetries: 1, retryDelayMs: 0, quotaWarningThreshold: 500 }, quota: { dailyLimit: 10000 }, youtube: { apiKey: 'test' }, paths: { channelsConfig: '' } },
}));

vi.mock('../../src/config.js', () => ({ config: state.config }));
vi.mock('../../src/utils/logger.js', () => ({
  logger: new Proxy({}, { get: () => (message: unknown) => { state.messages.push(typeof message === 'string' ? message : JSON.stringify(message)); } }),
}));
vi.mock('../../src/firebase/client.js', () => {
  function doc(path: string) {
    return {
      id: path.split('/').at(-1), path,
      set: async (data: Record<string, unknown>, options?: { merge: boolean }) => state.documents.set(path, { ...(options?.merge ? state.documents.get(path) : {}), ...data }),
      get: async () => ({ id: path.split('/').at(-1), exists: state.documents.has(path), data: () => ({ ...state.documents.get(path) }) }),
      collection: (name: string) => collection(`${path}/${name}`),
    };
  }
  function collection(path: string, predicate: (data: Record<string, unknown>) => boolean = () => true) {
    const matching = () => [...state.documents.entries()].filter(([key, data]) => key.startsWith(path + '/') && key.slice(path.length + 1).indexOf('/') === -1 && predicate(data));
    return {
      doc: (id: string) => doc(`${path}/${id}`),
      get: async () => ({ docs: matching().map(([key, value]) => ({ id: key.split('/').at(-1), data: () => ({ ...value }) })) }),
      select: () => collection(path),
      where: (field: string, _operator: string, value: unknown) => collection(path, (data) => data[field] !== undefined && data[field] !== value),
      count: () => ({ get: async () => ({ data: () => ({ count: matching().length }) }) }),
    };
  }
  const db = {
    collection,
    getAll: (...refs: ReturnType<typeof doc>[]) => Promise.all(refs.map((ref) => ref.get())),
    batch: () => {
      const operations: Array<() => Promise<unknown>> = [];
      return {
        set: (ref: ReturnType<typeof doc>, data: Record<string, unknown>, options: { merge: boolean }) => operations.push(() => ref.set(data, options)),
        commit: async () => { for (const operation of operations) await operation(); },
      };
    },
  };
  return { initializeFirebase: () => ({}), getDb: () => db };
});
vi.mock('../../src/youtube/resolver.js', () => ({
  resolveChannelUrl: async (url: string) => {
    state.resolved.push(url);
    const { QuotaExhaustedError } = await import('../../src/youtube/client.js');
    if (url === state.quotaEndsAt) throw new QuotaExhaustedError();
    return { channelId: url.split('/').at(-1), quotaCost: 0, resolvedFrom: 'channelId' };
  },
}));
vi.mock('../../src/youtube/client.js', async (original) => ({
  ...await original(),
  isQuotaLow: () => state.lowChecks.shift() ?? false,
  getQuotaUsed: () => 0, getQuotaRemaining: () => 10000, setQuotaUsed: () => {}, setIgnoreQuota: () => {},
}));
vi.mock('../../src/youtube/channels.js', async (original) => ({
  ...await original(),
  getChannelDetails: async (id: string) => ({ id, snippet: { title: 'Test', description: '', thumbnails: {}, publishedAt: '2025-01-01T00:00:00Z' }, statistics: { subscriberCount: '1000', videoCount: '100', viewCount: '10000' } }),
}));
vi.mock('../../src/youtube/videos.js', async (original) => ({
  ...await original(),
  getPlaylistVideos: async (_playlist: string, token?: string) => {
    const i = token ? Number(token) : 0;
    return { items: state.pages[i].map((videoId) => ({ videoId })), nextPageToken: i + 1 < state.pages.length ? String(i + 1) : null, totalResults: state.pages.flat().length };
  },
  getShortVideoIds: async () => state.shortIds,
  getVideoDetails: async (ids: string[]) => {
    state.detailRequests++;
    if (state.quotaEndsInDetails) throw new (await import('../../src/youtube/client.js')).QuotaExhaustedError();
    if (state.failDetails) throw new Error('simulated transient API failure');
    return ids.map((id) => ({ id, snippet: { title: id, description: '', publishedAt: '2025-01-01T00:00:00Z', thumbnails: {}, categoryId: '22', tags: [] }, contentDetails: { duration: id.startsWith('s') ? 'PT40S' : 'PT10M', definition: 'hd', caption: 'false', licensedContent: false }, statistics: { viewCount: '100', ...(state.hiddenLikes ? {} : { likeCount: '1' }), commentCount: '1' } }));
  },
}));
vi.mock('../../src/scraper/thumbnail.js', () => ({
  processChannelThumbnail: async () => 'channel_thumbnails/UCaaaaaaaaaaaaaaaaaaaaaa.jpg',
  processThumbnailBatch: async (ids: string[], channelId: string) => {
    state.thumbnailRequests.push(...ids);
    return ids.map((videoId) => state.thumbnailMissingIds.has(videoId) ? { videoId, success: false, unavailable: true } : state.thumbnailFailureIds.has(videoId) ? { videoId, success: false, error: 'temporary download failure' } : { videoId, success: true, storagePath: `thumbnails/${channelId}/${videoId}.jpg` });
  },
}));

import { processChannel, updateChannel, refreshChannel, runScraper, parseChannelsConfig } from '../../src/scraper/index.js';
import { createInitialProgress } from '../../src/firebase/firestore.js';

const channelId = 'UCaaaaaaaaaaaaaaaaaaaaaa';
const input = { url: `https://youtube.com/channel/${channelId}`, category: 'test', priority: 1 };
const settings = { maxVideosPerChannel: null, includeShorts: false, includePrivate: false, skipShortThumbnails: true };
const progressKey = `scrape_progress/${channelId}`;
const videoKey = (id: string) => `channels/${channelId}/videos/${id}`;
const page = (prefix: string) => Array.from({ length: 50 }, (_, i) => `${prefix}${String(i).padStart(10, '0')}`);
function completeExistingChannel() {
  state.documents.set(progressKey, { ...createInitialProgress(channelId, 'Test', input.url, 150), status: 'completed' });
  state.documents.set(`channels/${channelId}`, { channelId, thumbnailStoragePath: `channel_thumbnails/${channelId}.jpg` });
}
beforeEach(() => {
  state.shortIds.clear(); state.thumbnailMissingIds.clear(); state.hiddenLikes = false; state.quotaEndsAt = ''; state.quotaEndsInDetails = false; state.detailRequests = 0; state.resolved = []; state.messages = [];
  state.documents.clear(); state.lowChecks = []; state.pages = []; state.thumbnailRequests = []; state.failDetails = false; state.thumbnailFailureIds.clear();
});
describe('scraper recovery', () => {
  it('replays playlist enumeration after a quota stop without losing collected IDs', async () => {
    const newer = page('a'); const older = page('b'); state.pages = [newer, older];
    state.lowChecks = [false, true];
    expect((await processChannel(input, settings)).success).toBe(false);
    expect(state.documents.get(progressKey)?.lastPlaylistPageToken).toBeNull();
    expect(state.documents.has(videoKey(newer[0]))).toBe(false);
    expect((await processChannel(input, settings)).success).toBe(true);
    expect(state.documents.get(progressKey)?.status).toBe('completed');
    expect(state.documents.get(progressKey)?.videosProcessed).toBe(100);
    for (const id of [...newer, ...older]) expect(state.documents.get(videoKey(id))?.thumbnailStoragePath).toBeTruthy();
  });

  it('finishes each metadata batch with thumbnails before stopping and resumes without duplicate counts', async () => {
    const first = page('a'); const second = page('b'); state.pages = [first, second];
    state.lowChecks = [false, false, false, true];
    expect((await processChannel(input, settings)).success).toBe(false);
    expect(state.documents.get(videoKey(first[0]))?.thumbnailStoragePath).toBeTruthy();
    expect((await processChannel(input, settings)).success).toBe(true);
    expect(state.documents.get(progressKey)?.videosProcessed).toBe(100);
    expect(state.documents.get(progressKey)?.thumbnailsDownloaded).toBe(100);
    expect(state.thumbnailRequests).toHaveLength(100);
    for (const id of [...first, ...second]) expect(state.documents.get(videoKey(id))?.thumbnailStoragePath).toBeTruthy();
  });

  it('repairs old completed checkpoints containing unsaved pages and unfinished thumbnails', async () => {
    completeExistingChannel(); const first = page('a'); const second = page('b'); state.pages = [first, second];
    state.documents.set(progressKey, { ...state.documents.get(progressKey), lastPlaylistPageToken: '1', videosProcessed: 50, lastProcessedVideoId: first.at(-1) });
    first.forEach((videoId) => state.documents.set(videoKey(videoId), { videoId, channelId, isShort: false, thumbnailStoragePath: '' }));
    expect((await processChannel(input, settings)).success).toBe(true);
    expect(state.documents.get(progressKey)?.videosProcessed).toBe(100);
    expect(state.documents.get(progressKey)?.thumbnailsDownloaded).toBe(100);
    expect(state.documents.get(progressKey)?.lastCompletedPlaylistVideoId).toBe(first[0]);
  });

  it('retains the last successful update marker until all new videos are durable', async () => {
    completeExistingChannel(); const first = page('a'); const second = page('b'); const old = page('c');
    state.documents.set(progressKey, { ...state.documents.get(progressKey), lastCompletedPlaylistVideoId: old[0] });
    state.pages = [first, second, old]; old.forEach((id) => state.documents.set(videoKey(id), { videoId: id, thumbnailStoragePath: `thumbnails/${id}.jpg` }));
    state.lowChecks = [false, false, false, false, true];
    expect(await updateChannel(input, settings)).toMatchObject({ success: false, newVideos: 50, error: 'Quota exhausted' });
    expect(state.documents.get(progressKey)?.lastCompletedPlaylistVideoId).toBe(old[0]);
    expect(await updateChannel(input, settings)).toMatchObject({ success: true, newVideos: 50 });
    expect(state.documents.has(videoKey(second[0]))).toBe(true);
    expect(state.documents.get(progressKey)?.lastCompletedPlaylistVideoId).toBe(first[0]);
    expect(state.documents.get(progressKey)?.videosProcessed).toBe(150);
    expect(state.thumbnailRequests).toHaveLength(100);
  });

  it('repairs missing older videos in a legacy update even when the newest page already exists', async () => {
    completeExistingChannel(); const first = page('a'); const second = page('b'); state.pages = [first, second];
    first.forEach((id) => state.documents.set(videoKey(id), { videoId: id, thumbnailStoragePath: `thumbnails/${id}.jpg` }));
    expect(await updateChannel(input, settings)).toMatchObject({ success: true, newVideos: 50 });
    expect(state.documents.get(progressKey)?.videosProcessed).toBe(100);
    expect(state.documents.has(videoKey(second[0]))).toBe(true);
  });

  it.each(['full', 'update'])('retries failed thumbnails after a %s scrape without declaring completion', async (mode) => {
    const ids = page('a'); state.pages = [ids]; state.thumbnailFailureIds.add(ids[0]);
    if (mode === 'update') completeExistingChannel();
    const run = () => mode === 'full' ? processChannel(input, settings) : updateChannel(input, settings);
    expect((await run()).success).toBe(false);
    expect(state.documents.get(progressKey)?.lastCompletedPlaylistVideoId).toBeUndefined();
    expect(state.documents.get(videoKey(ids[0]))?.thumbnailStoragePath).toBe('');
    state.thumbnailFailureIds.clear();
    expect((await run()).success).toBe(true);
    expect(state.documents.get(videoKey(ids[0]))?.thumbnailStoragePath).toBeTruthy();
    expect(state.documents.get(progressKey)?.thumbnailsDownloaded).toBe(50);
    expect(state.thumbnailRequests).toHaveLength(51);
  });

  it.each(['full', 'update'])('one thumbnail that keeps failing does not hold back older videos in a %s scrape', async (mode) => {
    const newer = page('a'); const older = page('b'); state.pages = [newer, older]; state.thumbnailFailureIds.add(newer[0]);
    if (mode === 'update') completeExistingChannel();
    const result = mode === 'full' ? await processChannel(input, settings) : await updateChannel(input, settings);
    expect(result).toMatchObject({ success: false, thumbnailsDownloaded: 99, error: expect.stringContaining('1 thumbnail(s) failed') });
    for (const id of older) expect(state.documents.get(videoKey(id))?.thumbnailStoragePath).toBeTruthy();
  });

  it('completes a channel with a video that has no thumbnail, and does not ask for it again', async () => {
    const ids = page('a'); state.pages = [ids]; state.thumbnailMissingIds.add(ids[0]);
    expect((await processChannel(input, settings)).success).toBe(true);
    expect(state.documents.get(progressKey)?.status).toBe('completed');
    expect(state.documents.get(videoKey(ids[0]))).toMatchObject({ thumbnailStoragePath: '', thumbnailUnavailable: true });
    state.thumbnailRequests = []; state.documents.set(progressKey, { ...state.documents.get(progressKey), recentPlaylistVideoIds: [], lastCompletedPlaylistVideoId: null });
    expect((await updateChannel(input, settings)).success).toBe(true);
    expect(state.thumbnailRequests).toEqual([]);
  });

  it('an update finds its place although the newest video of the last scan was deleted', async () => {
    const all = [...page('a'), ...page('b'), ...page('c')]; const limited = { ...settings, maxVideosPerChannel: 50 };
    state.pages = [all.slice(0, 50), all.slice(50, 100), all.slice(100)];
    expect((await processChannel(input, limited)).success).toBe(true);
    const later = ['new0000001', ...all.slice(3)]; state.pages = [later.slice(0, 50), later.slice(50, 100), later.slice(100)];
    expect(await updateChannel(input, limited)).toMatchObject({ success: true, newVideos: 1 });
    expect(await updateChannel(input, limited)).toMatchObject({ success: true, newVideos: 0 });
  });

  it('an update that no longer finds its place still keeps to maxVideosPerChannel', async () => {
    completeExistingChannel(); state.documents.set(progressKey, { ...state.documents.get(progressKey), lastCompletedPlaylistVideoId: 'deleted' });
    state.pages = [page('a'), page('b'), page('c')];
    expect(await updateChannel(input, { ...settings, maxVideosPerChannel: 60 })).toMatchObject({ success: true, newVideos: 60 });
  });

  it('leaves out Shorts that only the Shorts playlist reveals', async () => {
    const ids = page('s'); state.pages = [ids]; state.shortIds = new Set(ids.slice(0, 3));
    expect((await processChannel(input, settings)).videosProcessed).toBe(47);
    completeExistingChannel(); state.documents.delete(videoKey(ids[9]));
    state.shortIds.add(ids[9]);
    expect(await updateChannel(input, settings)).toMatchObject({ success: true, newVideos: 0 });
  });

  it('a refresh replaces the like count with "unknown" once the likes are hidden', async () => {
    completeExistingChannel(); state.documents.set(videoKey('v0000000000'), { videoId: 'v0000000000', likeCount: 5000 }); state.hiddenLikes = true;
    expect((await refreshChannel(input, settings)).success).toBe(true);
    expect(state.documents.get(videoKey('v0000000000'))).toMatchObject({ likeCount: null, calculated: { engagementRate: null } });
  });

  it.each(['update', 'refresh'])('preserves stored channel thumbnails on %s', async (mode) => {
    completeExistingChannel(); state.pages = [[]];
    if (mode === 'update') await updateChannel(input, settings); else await refreshChannel(input, settings);
    expect(state.documents.get(`channels/${channelId}`)?.thumbnailStoragePath).toBe(`channel_thumbnails/${channelId}.jpg`);
  });

  it('reports failure without recording a completed refresh when every API batch failed', async () => {
    completeExistingChannel(); state.documents.set(videoKey('v0000000000'), { videoId: 'v0000000000', viewCount: 100 }); state.failDetails = true;
    expect(await refreshChannel(input, settings)).toMatchObject({ success: false, videosRefreshed: 0 });
    expect(state.documents.get(progressKey)?.lastRefreshAt).toBeUndefined();
    expect(state.documents.get(videoKey('v0000000000'))?.viewCount).toBe(100);
  });

  it('does not record a completed refresh after quota exhaustion', async () => {
    completeExistingChannel();
    for (const prefix of ['a', 'b', 'c', 'd', 'e', 'f']) for (const videoId of page(prefix)) state.documents.set(videoKey(videoId), { videoId });
    state.lowChecks = [false, true];
    expect(await refreshChannel(input, settings)).toMatchObject({ success: false, videosRefreshed: 250, error: 'Quota exhausted' });
    expect(state.documents.get(progressKey)?.lastRefreshAt).toBeUndefined();
  });
});

it('a refresh ends when YouTube says the quota is used up', async () => {
  completeExistingChannel();
  for (const prefix of ['a', 'b', 'c', 'd', 'e', 'f']) for (const videoId of page(prefix)) state.documents.set(videoKey(videoId), { videoId });
  state.quotaEndsInDetails = true;
  expect(await refreshChannel(input, settings)).toMatchObject({ success: false, videosRefreshed: 0, error: 'Quota exhausted' });
  expect(state.detailRequests).toBe(5); // one round of requests that were sent together
});

describe('a run over several channels', () => {
  const urls = ['b', 'c', 'd'].map((letter) => `https://youtube.com/channel/UC${letter.repeat(22)}`);
  const progressOf = (url: string) => state.documents.get(`scrape_progress/${url.split('/').at(-1)}`);
  beforeEach(() => {
    state.config.paths.channelsConfig = join(tmpdir(), `channels-${process.pid}.json`);
    writeFileSync(state.config.paths.channelsConfig, JSON.stringify({ channels: urls.map((url) => ({ url, category: 'test', priority: 1 })), settings }));
    state.pages = [page('a')];
  });
  const complete = () => urls.forEach((url) => {
    const id = url.split('/').at(-1)!;
    state.documents.set(`scrape_progress/${id}`, { ...createInitialProgress(id, 'Test', url, 1), status: 'completed', lastCompletedPlaylistVideoId: 'a0000000000' });
    state.documents.set(`channels/${id}/videos/a0000000000`, { videoId: 'a0000000000', thumbnailStoragePath: 'x' });
  });

  it('ends when YouTube says the quota is used up, and marks no channel as failed', async () => {
    state.quotaEndsAt = urls[1];
    await runScraper({ ignoreQuota: true });
    expect(state.resolved).toEqual(urls.slice(0, 2));
    expect(progressOf(urls[0])?.status).toBe('completed');
    expect([...state.documents.keys()].filter((key) => key.startsWith('unresolved_channels/'))).toEqual([]);
    expect(state.messages.at(-1)).toMatch(/after midnight Pacific/);
  });

  it('a refresh that failed counts as failed when it follows an update', async () => {
    complete(); state.failDetails = true;
    await runScraper({ updateMode: true, refreshMode: true });
    expect(state.messages.join()).toContain('"Channels Processed":"0/3","Channels Failed":3');
    expect(state.messages.join()).not.toMatch(/All channels/);
    expect(state.messages.at(-1)).toMatch(/3 channel\(s\) failed.*--update --refresh/);
  });

  it('says so when every step worked', async () => {
    complete();
    await runScraper({ updateMode: true, refreshMode: true });
    expect(state.messages.join()).toContain('"Channels Processed":"3/3","Channels Failed":0');
    expect(state.messages.at(-1)).toMatch(/All channels/);
  });
});

describe('channel configuration validation', () => {
  it('loads the checked-in example and defaults omitted settings', () => {
    const example = JSON.parse(readFileSync(new URL('../../../config/channels.json.example', import.meta.url), 'utf8'));
    expect(parseChannelsConfig(example).settings).toEqual(settings);
  });
  it.each([null, [], {}, { channels: 'bad', settings }, { channels: [null], settings }, { channels: [{ ...input, priority: '1' }], settings }, { channels: [input], settings: { ...settings, maxVideosPerChannel: -1 } }, { channels: [input], settings: { ...settings, includeShorts: 'false' } }])('rejects malformed configuration %#', (value) => expect(() => parseChannelsConfig(value)).toThrow());
});
