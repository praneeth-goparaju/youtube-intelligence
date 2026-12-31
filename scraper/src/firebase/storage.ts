import { getBucket } from './client.js';
import axios from 'axios';
import { config } from '../config.js';
import { retry } from '../utils/helpers.js';

async function downloadImage(url: string): Promise<Buffer> {
  const response = await axios.get(url, {
    responseType: 'arraybuffer',
    timeout: 30000,
  });
  return Buffer.from(response.data);
}

async function uploadBuffer(buffer: Buffer, storagePath: string): Promise<string> {
  const bucket = getBucket();
  const file = bucket.file(storagePath);

  await file.save(buffer, {
    contentType: 'image/jpeg',
    metadata: {
      cacheControl: 'public, max-age=31536000',
    },
  });

  return storagePath;
}

/** Download an image, or return null when it does not exist. */
async function downloadImageIfExists(url: string): Promise<Buffer | null> {
  try {
    return await downloadImage(url);
  } catch (error) {
    if ((error as { response?: { status?: number } }).response?.status === 404) return null;
    throw error;
  }
}

/**
 * Store a video's thumbnail. Not every video has the large sizes, so the normal size is the second choice.
 * Returns null when YouTube has neither.
 */
export async function downloadAndUploadThumbnail(
  videoId: string,
  channelId: string
): Promise<string | null> {
  const storagePath = `thumbnails/${channelId}/${videoId}.jpg`;

  for (const quality of new Set([config.scraper.thumbnailQuality, 'mqdefault'])) {
    const stored = await retry(
      async () => {
        const buffer = await downloadImageIfExists(`https://img.youtube.com/vi/${videoId}/${quality}.jpg`);
        if (buffer) await uploadBuffer(buffer, storagePath);
        return buffer !== null;
      },
      config.scraper.maxRetries,
      config.scraper.retryDelayMs
    );
    if (stored) return storagePath;
  }
  return null;
}

export async function downloadAndUploadChannelThumbnail(
  channelId: string,
  thumbnailUrl: string
): Promise<string> {
  const storagePath = `channel_thumbnails/${channelId}.jpg`;

  return retry(
    async () => {
      const buffer = await downloadImage(thumbnailUrl);
      await uploadBuffer(buffer, storagePath);
      return storagePath;
    },
    config.scraper.maxRetries,
    config.scraper.retryDelayMs
  );
}

export async function fileExists(storagePath: string): Promise<boolean> {
  const bucket = getBucket();
  const file = bucket.file(storagePath);
  const [exists] = await file.exists();
  return exists;
}

export function getPublicUrl(storagePath: string): string {
  return `https://storage.googleapis.com/${config.firebase.storageBucket}/${storagePath}`;
}

export async function deleteFile(storagePath: string): Promise<void> {
  const bucket = getBucket();
  await bucket.file(storagePath).delete();
}

export async function getSignedUrl(storagePath: string, expiresInMs = 3600000): Promise<string> {
  const bucket = getBucket();
  const file = bucket.file(storagePath);
  const [url] = await file.getSignedUrl({
    action: 'read',
    expires: Date.now() + expiresInMs,
  });
  return url;
}
