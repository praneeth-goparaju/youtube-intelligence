import { Timestamp } from 'firebase-admin/firestore';

export type ProgressStatus = 'pending' | 'in_progress' | 'completed' | 'failed';
export type ProgressPhase = 'scraping' | 'thumbnails' | 'calculations';

export interface ScrapeProgress {
  channelId: string;
  channelTitle: string;
  sourceUrl: string;

  status: ProgressStatus;

  phase: ProgressPhase;
  totalVideos: number;
  videosProcessed: number;
  thumbnailsDownloaded: number;

  lastProcessedVideoId: string | null;
  lastPlaylistPageToken: string | null;
  lastCompletedPlaylistVideoId?: string | null;
  /** The newest videos of the last completed scan. An update reads new videos until it meets one of them. */
  recentPlaylistVideoIds?: string[];

  quotaUsed?: number;
  quotaDate?: string;  // ISO date string (YYYY-MM-DD) in Pacific Time

  lastUpdateAt?: Timestamp | null;
  lastUpdateNewVideos?: number;

  lastRefreshAt?: Timestamp | null;
  lastRefreshVideosUpdated?: number;

  startedAt: Timestamp;
  lastProcessedAt: Timestamp;
  completedAt: Timestamp | null;

  errorMessage: string | null;
  errorStack: string | null;
  retryCount: number;
}

export interface UnresolvedChannel {
  id: string;
  sourceUrl: string;
  errorMessage: string;
  retryCount: number;
  firstSeenAt: Timestamp;
  lastAttemptAt: Timestamp;
}

export interface SessionStats {
  startTime: Date;
  channelsCompleted: number;
  channelsTotal: number;
  videosScraped: number;
  thumbnailsDownloaded: number;
  thumbnailsFailed: number;
  quotaUsed: number;
  quotaTotal: number;
}
