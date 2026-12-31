import { callYoutube, YoutubeRequestError } from './client.js';
import { Timestamp } from 'firebase-admin/firestore';
import { Video, PlaylistItem, CalculatedMetrics, VideoThumbnails } from '../types/index.js';
import { parseDuration, isShortVideoDetailed } from '../utils/duration.js';
import {
  daysBetween,
  getDayOfWeek,
  getHourIST,
  VIDEO_CATEGORIES,
} from '../utils/helpers.js';
import { logger } from '../utils/logger.js';

interface PlaylistPageResult {
  items: PlaylistItem[];
  nextPageToken: string | null;
  totalResults: number;
}

/**
 * Get one page of a playlist, newest video first for a channel's uploads.
 */
export async function getPlaylistVideos(
  playlistId: string,
  pageToken?: string
): Promise<PlaylistPageResult> {
  const data = await callYoutube(1, (youtube) => youtube.playlistItems.list({
    part: ['snippet'],
    playlistId,
    maxResults: 50,
    pageToken,
  }));

  return {
    items: (data.items || []).map((item) => ({
      videoId: item.snippet?.resourceId?.videoId || '',
      publishedAt: item.snippet?.publishedAt || '',
      title: item.snippet?.title || '',
      description: item.snippet?.description || '',
    })),
    nextPageToken: data.nextPageToken || null,
    totalResults: data.pageInfo?.totalResults || 0,
  };
}

/**
 * Find out which of these videos are Shorts, from the channel's Shorts playlist.
 *
 * The API has no field for it. YouTube keeps a playlist "UUSH..." next to the uploads playlist "UU...",
 * but does not document it. Without that playlist only Shorts with a hashtag or an own link are recognised
 * (isShortVideoDetailed). Reads until a page has none of the videos, because older pages have none either.
 */
export async function getShortVideoIds(channelId: string, videoIds: string[]): Promise<Set<string>> {
  const wanted = new Set(videoIds);
  const shorts = new Set<string>();
  let pageToken: string | undefined;
  try {
    while (shorts.size < wanted.size) {
      const page = await getPlaylistVideos(`UUSH${channelId.slice(2)}`, pageToken);
      const found = page.items.map((item) => item.videoId).filter((id) => wanted.has(id));
      found.forEach((id) => shorts.add(id));
      if (found.length === 0 || !page.nextPageToken) break;
      pageToken = page.nextPageToken;
    }
  } catch (error) {
    if (!(error instanceof YoutubeRequestError) || error.status === undefined || error.status >= 500) throw error;
    if (error.status !== 404) logger.warn(`No list of Shorts for ${channelId}, only tagged ones are recognised: ${error.message}`);
  }
  return shorts;
}

export interface YouTubeVideoData {
  id: string;
  snippet: {
    title: string;
    description: string;
    publishedAt: string;
    thumbnails: {
      default?: { url: string };
      medium?: { url: string };
      high?: { url: string };
      standard?: { url: string };
      maxres?: { url: string };
    };
    tags?: string[];
    categoryId: string;
    defaultLanguage?: string;
    defaultAudioLanguage?: string;
  };
  contentDetails: {
    duration: string;
    definition: string;
    caption: string;
    licensedContent: boolean;
  };
  statistics: {
    viewCount?: string;
    likeCount?: string;
    commentCount?: string;
  };
  topicDetails?: {
    topicCategories?: string[];
  };
  status?: {
    madeForKids: boolean;
  };
}

/**
 * Get detailed video information for a batch of video IDs
 */
export async function getVideoDetails(videoIds: string[]): Promise<YouTubeVideoData[]> {
  if (videoIds.length === 0) return [];
  if (videoIds.length > 50) {
    throw new Error(`Batch size exceeds 50: ${videoIds.length}`);
  }

  const { items } = await callYoutube(1, (youtube) => youtube.videos.list({
    part: ['snippet', 'contentDetails', 'statistics', 'topicDetails', 'status'],
    id: videoIds,
  }));
  return (items || []) as unknown as YouTubeVideoData[];
}

/** Read the counts. YouTube leaves out likes that are hidden and comments that are switched off: null. */
export function readStatistics(statistics: YouTubeVideoData['statistics']): {
  viewCount: number; likeCount: number | null; commentCount: number | null;
} {
  const count = (value: string | undefined): number | null => {
    const number = parseInt(value ?? '', 10);
    return Number.isNaN(number) ? null : number;
  };
  return {
    viewCount: count(statistics.viewCount) ?? 0,
    likeCount: count(statistics.likeCount),
    commentCount: count(statistics.commentCount),
  };
}

/**
 * Calculate derived metrics for a video
 * @param subscriberCount - Channel subscriber count, or null if hidden
 */
export function calculateVideoMetrics(
  video: {
    publishedAt: Date;
    viewCount: number;
    likeCount: number | null;
    commentCount: number | null;
    tags: string[];
  },
  subscriberCount: number | null
): CalculatedMetrics {
  const now = new Date();
  const daysSince = Math.max(1, daysBetween(video.publishedAt, now));
  const percentOfViews = (count: number | null): number | null => {
    if (count === null) return null;
    return video.viewCount > 0 ? (count / video.viewCount) * 100 : 0;
  };

  return {
    // Unknown while the likes are hidden. With comments switched off there are none, so the likes are all of it.
    engagementRate: percentOfViews(video.likeCount === null ? null : video.likeCount + (video.commentCount ?? 0)),
    likeRatio: percentOfViews(video.likeCount),
    commentRatio: percentOfViews(video.commentCount),
    viewsPerSubscriber: (subscriberCount !== null && subscriberCount > 0)
      ? video.viewCount / subscriberCount
      : 0,
    viewsPerDay: video.viewCount / daysSince,
    publishDayOfWeek: getDayOfWeek(video.publishedAt),
    publishHourIST: getHourIST(video.publishedAt),
    tagCount: video.tags.length,
  };
}

/**
 * Transform YouTube API video data to our Video schema
 * @param subscriberCount - Channel subscriber count, or null if hidden
 * @param inShortsPlaylist - Whether the channel's Shorts playlist contains the video
 */
export function transformVideoData(
  data: YouTubeVideoData,
  channelId: string,
  subscriberCount: number | null,
  inShortsPlaylist = false
): Omit<Video, 'thumbnailStoragePath'> {
  const publishedAt = new Date(data.snippet.publishedAt);
  const durationSeconds = parseDuration(data.contentDetails.duration);

  const thumbnails: VideoThumbnails = {
    default: data.snippet.thumbnails.default?.url || '',
    medium: data.snippet.thumbnails.medium?.url || '',
    high: data.snippet.thumbnails.high?.url || '',
    standard: data.snippet.thumbnails.standard?.url || null,
    maxres: data.snippet.thumbnails.maxres?.url || null,
  };

  const { viewCount, likeCount, commentCount } = readStatistics(data.statistics);
  const tags = data.snippet.tags || [];

  const calculated = calculateVideoMetrics(
    {
      publishedAt,
      viewCount,
      likeCount,
      commentCount,
      tags,
    },
    subscriberCount
  );

  return {
    videoId: data.id,
    channelId,

    title: data.snippet.title,
    description: data.snippet.description,
    publishedAt: Timestamp.fromDate(publishedAt),

    thumbnails,

    duration: data.contentDetails.duration,
    durationSeconds,

    viewCount,
    likeCount,
    commentCount,

    tags,

    categoryId: data.snippet.categoryId,
    categoryName: VIDEO_CATEGORIES[data.snippet.categoryId] || 'Unknown',
    defaultLanguage: data.snippet.defaultLanguage || null,
    defaultAudioLanguage: data.snippet.defaultAudioLanguage || null,
    madeForKids: data.status?.madeForKids || false,

    definition: data.contentDetails.definition,
    caption: data.contentDetails.caption === 'true',
    licensedContent: data.contentDetails.licensedContent,

    topicCategories: data.topicDetails?.topicCategories || [],

    isShort: isShortVideoDetailed({ durationSeconds, title: data.snippet.title, description: data.snippet.description, publishedAt, videoId: data.id, inShortsPlaylist }).isShort,
    videoUrl: `https://www.youtube.com/watch?v=${data.id}`,

    scrapedAt: Timestamp.now(),

    calculated,
  };
}

export function getThumbnailUrl(videoId: string, quality: string = 'mqdefault'): string {
  return `https://img.youtube.com/vi/${videoId}/${quality}.jpg`;
}
