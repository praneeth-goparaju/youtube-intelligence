import { Timestamp } from 'firebase-admin/firestore';

export interface VideoThumbnails {
  default: string;
  medium: string;
  high: string;
  standard: string | null;
  maxres: string | null;
}

export interface CalculatedMetrics {
  /** Null when the likes are hidden. */
  engagementRate: number | null;
  likeRatio: number | null;
  /** Null when comments are switched off. */
  commentRatio: number | null;
  viewsPerSubscriber: number;
  viewsPerDay: number;
  performancePercentile?: number;
  publishDayOfWeek: string;
  publishHourIST: number;
  tagCount: number;
}

export interface Video {
  videoId: string;
  channelId: string;

  title: string;
  description: string;
  publishedAt: Timestamp;

  thumbnails: VideoThumbnails;
  thumbnailStoragePath: string;
  /** YouTube has no thumbnail for this video. */
  thumbnailUnavailable?: boolean;

  duration: string;
  durationSeconds: number;

  viewCount: number;
  /** Null when the channel hides it. */
  likeCount: number | null;
  commentCount: number | null;

  tags: string[];

  categoryId: string;
  categoryName: string;
  defaultLanguage: string | null;
  defaultAudioLanguage: string | null;
  madeForKids: boolean;

  definition: string;
  caption: boolean;
  licensedContent: boolean;

  topicCategories: string[];

  isShort: boolean;
  videoUrl: string;

  scrapedAt: Timestamp;

  calculated: CalculatedMetrics;
}

export interface PlaylistItem {
  videoId: string;
  publishedAt: string;
  title: string;
  description: string;
}
