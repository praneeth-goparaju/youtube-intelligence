import { Video } from '../types/index.js';
import { transformVideoData, YouTubeVideoData } from '../youtube/videos.js';
import { ThumbnailResult } from './thumbnail.js';

/**
 * Transform a batch of raw YouTube video details into Video records, dropping
 * Shorts unless includeShorts is set. shortIds are the videos in the channel's Shorts playlist.
 */
export function transformAndFilterVideos(
  videoData: YouTubeVideoData[],
  channelId: string,
  subscriberCount: number | null,
  includeShorts: boolean,
  shortIds: ReadonlySet<string> = new Set()
): Video[] {
  const videos: Video[] = [];
  for (const data of videoData) {
    const video = transformVideoData(data, channelId, subscriberCount, shortIds.has(data.id));

    if (!includeShorts && video.isShort) {
      continue;
    }

    videos.push({
      ...video,
      thumbnailStoragePath: '',
    });
  }
  return videos;
}

/**
 * Apply downloaded thumbnail storage paths back onto their Video records.
 *
 * Mutates the passed videos in place; only successful downloads are applied,
 * so videos whose thumbnail failed keep their existing path. A video that has
 * no thumbnail at all is marked, so that later runs do not ask for it again.
 */
export function applyThumbnailPaths(videos: Video[], thumbnailResults: ThumbnailResult[]): void {
  const pathMap = new Map(
    thumbnailResults.filter((r) => r.success).map((r) => [r.videoId, r.storagePath!])
  );

  const unavailable = new Set(thumbnailResults.filter((r) => r.unavailable).map((r) => r.videoId));

  for (const video of videos) {
    const path = pathMap.get(video.videoId);
    if (path) {
      video.thumbnailStoragePath = path;
    }
    if (unavailable.has(video.videoId)) {
      video.thumbnailUnavailable = true;
    }
  }
}
