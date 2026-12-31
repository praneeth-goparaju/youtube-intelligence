import { ApiError, GoogleGenAI } from '@google/genai';
import { defineSecret } from 'firebase-functions/params';
import { generateGeminiJson } from './gemini-client';

export const geminiApiKey = defineSecret('GOOGLE_API_KEY');

let client: GoogleGenAI | undefined;

function getClient(): GoogleGenAI {
  if (!client) {
    const apiKey = geminiApiKey.value();
    if (!apiKey) {
      throw new Error('GOOGLE_API_KEY not configured. Set it using: firebase functions:secrets:set GOOGLE_API_KEY');
    }
    client = new GoogleGenAI({ apiKey });
  }
  return client;
}

/**
 * When to give up and answer from the templates. The endpoints that call Gemini have a longer
 * timeoutSeconds, so there is time left to send that answer.
 */
export const GEMINI_DEADLINE_MS = 100_000;
const CALL_TIMEOUT_MS = 55_000;
/** An attempt with less time than this would be paid for and thrown away. */
const MIN_ATTEMPT_MS = 10_000;

const MAX_ATTEMPTS = 3;
const BASE_DELAY_MS = 1000;

function delay(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

/** Reject after the time limit even if the request itself never settles. */
async function withTimeLimit<T>(work: Promise<T>, ms: number): Promise<T> {
  let timer: NodeJS.Timeout | undefined;
  const limit = new Promise<never>((_resolve, reject) => {
    timer = setTimeout(() => reject(new Error(`Gemini did not answer within ${Math.round(ms / 1000)} s`)), ms);
  });
  try {
    return await Promise.race([work, limit]);
  } finally {
    clearTimeout(timer);
  }
}

/** A rejected request or a wrong key stays wrong. Rate limits, server faults and network errors can pass. */
function canPass(error: unknown): boolean {
  return !(error instanceof ApiError) || error.status === 429 || error.status >= 500;
}

/**
 * Generate recommendation using Gemini with retry logic. Settles within GEMINI_DEADLINE_MS.
 */
export async function generateWithGemini(prompt: string): Promise<string> {
  const client = getClient();
  const deadline = Date.now() + GEMINI_DEADLINE_MS;

  for (let attempt = 1; ; attempt++) {
    const timeoutMs = Math.min(CALL_TIMEOUT_MS, deadline - Date.now());
    try {
      return await withTimeLimit(generateGeminiJson(client, prompt, timeoutMs), timeoutMs);
    } catch (error) {
      const isRateLimit = error instanceof ApiError && error.status === 429;
      const waitTime = BASE_DELAY_MS * 2 ** (attempt - 1) * (isRateLimit ? 2 : 1);
      const timeLeft = deadline - Date.now() - waitTime;
      if (attempt === MAX_ATTEMPTS || !canPass(error) || timeLeft < MIN_ATTEMPT_MS) {
        console.error(`Gemini generation failed after ${attempt} attempts:`, error);
        throw error;
      }
      console.warn(`Gemini attempt ${attempt} failed: ${error instanceof Error ? error.message : error}. Retrying in ${waitTime}ms...`);
      await delay(waitTime);
    }
  }
}
