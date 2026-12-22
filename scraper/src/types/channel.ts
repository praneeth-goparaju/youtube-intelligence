import { Timestamp } from 'firebase-admin/firestore';

export interface ChannelInput {
  url: string;
  category: string;
  priority: number;
}

export interface ChannelsConfig {
  channels: ChannelInput[];
  settings: {
    maxVideosPerChannel: number | null;
    includeShorts: boolean;
    includePrivate: boolean;
    skipShortThumbnails: boolean;
  };
}

export interface Channel {
  channelId: string;

  channelTitle: string;
  channelDescription: string;
  customUrl: string;

  subscriberCount: number | null;  // null if channel hides subscriber count
  videoCount: number;
  viewCount: number;

  thumbnailUrl: string;
  thumbnailStoragePath: string;
  bannerUrl: string | null;

  country: string | null;
  publishedAt: Timestamp;

  category: string;
  priority: number;

  sourceUrl: string;
  scrapedAt: Timestamp;
  lastUpdatedAt: Timestamp;

  avgViewsPerVideo?: number;
  avgEngagementRate?: number;
  uploadFrequency?: string;
}

export interface ResolvedChannel {
  channelId: string;
  resolvedFrom: 'handle' | 'channelId' | 'customUrl' | 'user';
  quotaCost: number;
}
