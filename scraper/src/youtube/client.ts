import { google, youtube_v3 } from 'googleapis';
import { config } from '../config.js';
import { delay, hideApiKeys } from '../utils/helpers.js';

let youtubeClient: youtube_v3.Youtube | null = null;
let quotaUsed = 0;
let quotaDate = '';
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
      retry: false, // callYoutube decides what is tried again
    });
  }
  return youtubeClient;
}

/** YouTube refuses all requests until midnight Pacific time. */
export class QuotaExhaustedError extends Error {
  constructor() {
    super('YouTube reports that the daily quota is used up');
    this.name = 'QuotaExhaustedError';
  }
}

export class YoutubeRequestError extends Error {
  constructor(message: string, readonly status?: number) {
    super(message);
    this.name = 'YoutubeRequestError';
  }
}

interface RequestFailure {
  message?: string;
  response?: { status?: number; data?: { error?: { errors?: Array<{ reason?: string }> } } };
}

/**
 * Send one request to YouTube and count its quota. Every request goes through here, because:
 * - the API key is part of the address, and network errors contain the address;
 * - a used-up quota must end the run instead of failing one channel after the other;
 * - only failures that can pass are worth another try.
 */
export async function callYoutube<T>(
  units: number,
  request: (youtube: youtube_v3.Youtube) => Promise<{ data: T }>
): Promise<T> {
  for (let attempt = 1; ; attempt++) {
    try {
      const { data } = await request(getYoutubeClient());
      addQuotaUsage(units);
      return data;
    } catch (error) {
      const { message, response } = error as RequestFailure;
      const reason = response?.data?.error?.errors?.[0]?.reason ?? '';
      if (['quotaExceeded', 'dailyLimitExceeded'].includes(reason)) {
        setQuotaUsed(Math.max(getQuotaUsed(), config.quota.dailyLimit));
        throw new QuotaExhaustedError();
      }

      const status = response?.status;
      const canPass = status === undefined || status === 429 || status >= 500 ||
        ['rateLimitExceeded', 'userRateLimitExceeded'].includes(reason);
      if (!canPass || attempt >= config.scraper.maxRetries) {
        // A new error without the original one, which holds the key in its request.
        throw new YoutubeRequestError(hideApiKeys(message ?? String(error)), status);
      }
      await delay(config.scraper.retryDelayMs * 2 ** (attempt - 1));
    }
  }
}

/** Today's date in Pacific time. YouTube resets the quota at midnight there. */
export function getPacificDate(): string {
  return new Intl.DateTimeFormat('en-CA', {
    timeZone: 'America/Los_Angeles', year: 'numeric', month: '2-digit', day: '2-digit',
  }).format(new Date());
}

export function getQuotaUsed(): number {
  const today = getPacificDate();
  if (quotaDate !== today) {
    quotaDate = today;
    quotaUsed = 0;
  }
  return quotaUsed;
}

export function setQuotaUsed(units: number): void {
  quotaDate = getPacificDate();
  quotaUsed = units;
}

export function addQuotaUsage(units: number): void {
  setQuotaUsed(getQuotaUsed() + units);
}

export function getQuotaRemaining(): number {
  return config.quota.dailyLimit - getQuotaUsed();
}

export function isQuotaLow(): boolean {
  if (ignoreQuotaChecks) return false;
  return getQuotaRemaining() <= config.scraper.quotaWarningThreshold;
}

export function setIgnoreQuota(ignore: boolean): void {
  ignoreQuotaChecks = ignore;
}
