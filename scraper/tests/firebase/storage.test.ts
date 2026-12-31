import axios from 'axios';
import { beforeEach, expect, it, vi } from 'vitest';

const { config, save } = vi.hoisted(() => ({
  config: { scraper: { maxRetries: 3, retryDelayMs: 1, thumbnailQuality: 'maxresdefault' }, firebase: { storageBucket: 'test' } },
  save: vi.fn(async () => {}),
}));
vi.mock('../../src/config.js', () => ({ config }));
vi.mock('../../src/firebase/client.js', () => ({ getBucket: () => ({ file: () => ({ save }) }) }));
vi.mock('axios');

import { downloadAndUploadThumbnail } from '../../src/firebase/storage.js';

const answers = (statuses: Record<string, number[]>) => vi.mocked(axios.get).mockImplementation(async (url) => {
  const status = statuses[url.split('/').at(-1)!.replace('.jpg', '')].shift()!;
  if (status !== 200) throw Object.assign(new Error(`status ${status}`), { response: { status } });
  return { data: Buffer.from('image') };
});
const requested = () => vi.mocked(axios.get).mock.calls.map(([url]) => url.split('/').at(-1));
beforeEach(() => { vi.clearAllMocks(); });

it('takes the normal size when the chosen one does not exist', async () => {
  answers({ maxresdefault: [404], mqdefault: [200] });
  expect(await downloadAndUploadThumbnail('video', 'channel')).toBe('thumbnails/channel/video.jpg');
  expect(requested()).toEqual(['maxresdefault.jpg', 'mqdefault.jpg']);
});

it('reports a video without any thumbnail as such, without asking again', async () => {
  answers({ maxresdefault: [404], mqdefault: [404] });
  expect(await downloadAndUploadThumbnail('video', 'channel')).toBeNull();
  expect(requested()).toHaveLength(2);
  expect(save).not.toHaveBeenCalled();
});

it('tries the chosen size again after a server fault', async () => {
  answers({ maxresdefault: [503, 200] });
  expect(await downloadAndUploadThumbnail('video', 'channel')).toBe('thumbnails/channel/video.jpg');
  expect(requested()).toEqual(['maxresdefault.jpg', 'maxresdefault.jpg']);
});
