import { describe, it, expect, vi } from 'vitest';

// Mock config so importing the transform chain (videos.js -> client.js -> config.js)
// doesn't require real environment variables at module load.
vi.mock('../../src/config.js', () => ({
  config: {
    scraper: { maxRetries: 3, retryDelayMs: 1000, apiTimeoutMs: 30000, quotaWarningThreshold: 500 },
    quota: { dailyLimit: 10000 },
    youtube: { apiKey: 'test-key' },
  },
}));

import { Firestore } from 'firebase-admin/firestore';
import { transformAndFilterVideos } from '../../src/scraper/video-processing.js';
import type { YouTubeVideoData } from '../../src/youtube/videos.js';

function makeVideoData(opts: { id: string; duration: string; title?: string; description?: string }): YouTubeVideoData {
  return {
    id: opts.id,
    snippet: {
      title: opts.title ?? 'Test Video',
      description: opts.description ?? '',
      publishedAt: '2024-01-15T10:00:00Z',
      thumbnails: { medium: { url: 'http://example.com/m.jpg' } },
      tags: ['tag1', 'tag2'],
      categoryId: '22',
    },
    contentDetails: { duration: opts.duration, definition: 'hd', caption: 'false', licensedContent: false },
    statistics: { viewCount: '1000', likeCount: '100', commentCount: '10' },
    status: { madeForKids: false },
  };
}

describe('transformAndFilterVideos', () => {
  it('transforms long videos and leaves thumbnailStoragePath empty', () => {
    const result = transformAndFilterVideos([makeVideoData({ id: 'aaaaaaaaaaa', duration: 'PT10M0S' })], 'UC123', 1000, false);
    expect(result).toHaveLength(1);
    expect(result[0].videoId).toBe('aaaaaaaaaaa');
    expect(result[0].isShort).toBe(false);
    expect(result[0].thumbnailStoragePath).toBe('');
    expect(result[0].calculated.tagCount).toBe(2);
  });

  it('drops Shorts when includeShorts is false', () => {
    const data = [
      makeVideoData({ id: 'longvideo01', duration: 'PT10M0S' }),
      makeVideoData({ id: 'shortvid001', duration: 'PT10S', title: 'Test #Shorts' }),
    ];
    const result = transformAndFilterVideos(data, 'UC123', 1000, false);
    expect(result.map((v) => v.videoId)).toEqual(['longvideo01']);
  });

  it('drops a Short without a hashtag when it is in the Shorts playlist', () => {
    const data = [makeVideoData({ id: 'quickdosa01', duration: 'PT40S', title: 'Quick dosa' }), makeVideoData({ id: 'trailer0001', duration: 'PT40S' })];
    expect(transformAndFilterVideos(data, 'UC123', 1000, false, new Set(['quickdosa01'])).map((v) => v.videoId)).toEqual(['trailer0001']);
    expect(transformAndFilterVideos(data, 'UC123', 1000, true, new Set(['quickdosa01'])).map((v) => v.isShort)).toEqual([true, false]);
  });

  it('keeps a long video even when the Shorts playlist lists it', () => {
    expect(transformAndFilterVideos([makeVideoData({ id: 'longvideo01', duration: 'PT10M' })], 'UC123', 1000, false, new Set(['longvideo01']))).toHaveLength(1);
  });

  it('stores hidden likes as unknown and not as zero', () => {
    const data = makeVideoData({ id: 'hiddenlikes', duration: 'PT10M' });
    delete data.statistics.likeCount;
    const [video] = transformAndFilterVideos([data], 'UC123', 1000, false);
    expect(video).toMatchObject({ viewCount: 1000, likeCount: null, commentCount: 10 });
    expect(video.calculated).toMatchObject({ engagementRate: null, likeRatio: null, commentRatio: 1 });
  });

  it('counts likes alone when comments are switched off', () => {
    const data = makeVideoData({ id: 'nocomments1', duration: 'PT10M' });
    delete data.statistics.commentCount;
    const [video] = transformAndFilterVideos([data], 'UC123', 1000, false);
    expect(video).toMatchObject({ likeCount: 100, commentCount: null });
    expect(video.calculated).toMatchObject({ engagementRate: 10, likeRatio: 10, commentRatio: null });
  });

  it('gives Firestore a video that it accepts when YouTube leaves fields out', () => {
    const data = makeVideoData({ id: 'upcoming001', duration: 'PT10M' });
    delete data.snippet.categoryId;
    data.contentDetails = { caption: 'false' };
    const [video] = transformAndFilterVideos([data], 'UC123', 1000, false);
    expect(video).toMatchObject({ duration: '', durationSeconds: 0, definition: '', licensedContent: false, categoryId: '', categoryName: 'Unknown' });
    const db = new Firestore({ projectId: 'offline' });
    expect(() => db.batch().set(db.doc('videos/upcoming001'), video)).not.toThrow();
  });

  it('keeps Shorts when includeShorts is true', () => {
    const data = [
      makeVideoData({ id: 'longvideo01', duration: 'PT10M0S' }),
      makeVideoData({ id: 'shortvid001', duration: 'PT10S', title: 'Test #Shorts' }),
    ];
    const result = transformAndFilterVideos(data, 'UC123', 1000, true);
    expect(result).toHaveLength(2);
  });
});
