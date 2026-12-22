import { describe, it, expect, vi } from 'vitest';

// Mock the Firebase client module to prevent config.ts from loading env vars
vi.mock('../../src/firebase/client.js', () => ({
  getDb: vi.fn(),
}));

// Mock Timestamp used by createInitialProgress
vi.mock('firebase-admin/firestore', () => ({
  Timestamp: {
    now: () => ({ seconds: 1234567890, nanoseconds: 0 }),
  },
}));

import { createInitialProgress } from '../../src/firebase/firestore.js';

describe('createInitialProgress', () => {
  it('should initialize counters to zero', () => {
    const progress = createInitialProgress('UC123456789012345678901', 'Ch', 'url', 50);

    expect(progress.videosProcessed).toBe(0);
    expect(progress.thumbnailsDownloaded).toBe(0);
    expect(progress.retryCount).toBe(0);
  });

  it('should set status to pending and phase to scraping', () => {
    const progress = createInitialProgress('UC123456789012345678901', 'Ch', 'url', 50);

    expect(progress.status).toBe('pending');
    expect(progress.phase).toBe('scraping');
  });
});
