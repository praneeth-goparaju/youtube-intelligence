import { downloadAndUploadThumbnail, downloadAndUploadChannelThumbnail } from '../firebase/storage.js';
import { config } from '../config.js';
import { delay } from '../utils/helpers.js';
import { logger } from '../utils/logger.js';

export interface ThumbnailResult {
  videoId: string;
  success: boolean;
  /** YouTube has no thumbnail for this video, so another try is of no use. */
  unavailable?: boolean;
  storagePath?: string;
  error?: string;
}

export async function processThumbnailBatch(
  videoIds: string[],
  channelId: string,
  onProgress?: (processed: number, total: number) => void
): Promise<ThumbnailResult[]> {
  const CONCURRENCY = 20;
  const results: ThumbnailResult[] = [];
  let nextIndex = 0;
  let processed = 0;

  async function worker(): Promise<void> {
    while (nextIndex < videoIds.length) {
      const idx = nextIndex++;
      const videoId = videoIds[idx];

      try {
        const storagePath = await downloadAndUploadThumbnail(videoId, channelId);
        if (storagePath === null) {
          results.push({ videoId, success: false, unavailable: true });
          logger.warn(`YouTube has no thumbnail for ${videoId}`);
        } else {
          results.push({ videoId, success: true, storagePath });
        }
      } catch (error) {
        results.push({
          videoId,
          success: false,
          error: (error as Error).message,
        });
        logger.warn(`Failed to download thumbnail for ${videoId}: ${(error as Error).message}`);
      }

      processed++;
      if (onProgress) {
        onProgress(processed, videoIds.length);
      }
    }
  }

  const workers = Array.from(
    { length: Math.min(CONCURRENCY, videoIds.length) },
    () => worker()
  );
  await Promise.all(workers);

  return results;
}

export async function processChannelThumbnail(
  channelId: string,
  thumbnailUrl: string
): Promise<string | null> {
  if (!thumbnailUrl) {
    return null;
  }

  try {
    return await downloadAndUploadChannelThumbnail(channelId, thumbnailUrl);
  } catch (error) {
    logger.warn(`Failed to download channel thumbnail: ${(error as Error).message}`);
    return null;
  }
}

export function getThumbnailStats(results: ThumbnailResult[]): {
  total: number;
  successful: number;
  failed: number;
  failedIds: string[];
} {
  const successful = results.filter((r) => r.success);
  const failed = results.filter((r) => !r.success);

  return {
    total: results.length,
    successful: successful.length,
    failed: failed.length,
    failedIds: failed.map((r) => r.videoId),
  };
}
