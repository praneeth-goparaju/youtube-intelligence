import { google, youtube_v3 } from 'googleapis';
import { config } from '../config.js';

let youtubeClient: youtube_v3.Youtube | null = null;
let quotaUsed = 0;
let ignoreQuotaChecks = false;

/**
 * Get or create YouTube API client
 * Includes timeout configuration to prevent indefinite hangs
 */
export function getYoutubeClient(): youtube_v3.Youtube {
  if (!youtubeClient) {
    youtubeClient = google.youtube({
      version: 'v3',
      auth: config.youtube.apiKey,
      timeout: config.scraper.apiTimeoutMs,
    });
  }
  return youtubeClient;
}

export function addQuotaUsage(units: number): void {
  quotaUsed += units;
}

export function getQuotaUsed(): number {
  return quotaUsed;
}

export function getQuotaRemaining(): number {
  return config.quota.dailyLimit - quotaUsed;
}

export function isQuotaLow(): boolean {
  if (ignoreQuotaChecks) return false;
  return getQuotaRemaining() <= config.scraper.quotaWarningThreshold;
}

export function setIgnoreQuota(ignore: boolean): void {
  ignoreQuotaChecks = ignore;
}

export function resetQuotaCounter(): void {
  quotaUsed = 0;
}

export function setQuotaUsed(units: number): void {
  quotaUsed = units;
}
