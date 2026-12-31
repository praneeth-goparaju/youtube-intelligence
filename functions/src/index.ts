import { onRequest, onCall, HttpsError, type CallableRequest, type Request } from 'firebase-functions/v2/https';
import { setGlobalOptions } from 'firebase-functions/v2';
import { defineSecret, defineString } from 'firebase-functions/params';
import { RecommendationEngine } from './engine';
import { geminiApiKey } from './gemini';
import {
  withHttpGuards, requireCallableAuth, parseAllowedOrigins, parseAllowedUids, type RateLimitConfig,
} from './middleware';
import {
  InvalidRequest, parseRecommendationRequest, parseIdeasRequest, parseGenerationRequest, parseGenerationType,
} from './request-validation';
import { saveGeneration, listGenerations } from './firebase';
import type { RecommendationResponse, IdeaGenerationResponse } from './types';

setGlobalOptions({
  region: 'us-central1',
  memory: '1GiB',
  timeoutSeconds: 60,
});

const apiKeyParam = defineSecret('RECOMMEND_API_KEY');

const allowedOriginsParam = defineString('ALLOWED_ORIGINS', {
  description: 'Comma-separated list of allowed origins for CORS',
  default: '',
});

const allowedUidsParam = defineString('ALLOWED_UIDS', {
  description: 'Comma-separated list of the Firebase accounts that may use the callables. Empty: nobody',
  default: '',
});

/** Longer than GEMINI_DEADLINE_MS, so the template answer still goes out when Gemini is slow. */
const GEMINI_ENDPOINT_TIMEOUT_SECONDS = 120;

const RATE_LIMIT_MAX = 100;
const RATE_LIMIT_WINDOW_MS = 60 * 60 * 1000;
const RATE_LIMIT: RateLimitConfig = { max: RATE_LIMIT_MAX, windowMs: RATE_LIMIT_WINDOW_MS };

const CALLABLE_LIMITS = { perUser: RATE_LIMIT, total: { max: 200, windowMs: RATE_LIMIT_WINDOW_MS } };

const getApiKey = (): string => apiKeyParam.value();

function getAllowedOrigins(): string[] | boolean {
  return parseAllowedOrigins(allowedOriginsParam.value());
}

/** An HTTP endpoint: access checks, then `answer`, whose result is sent as JSON. The caller never sees error details. */
function httpEndpoint(
  method: 'GET' | 'POST',
  failure: Record<string, string>,
  answer: (req: Request) => Promise<unknown>
) {
  return withHttpGuards({ method, getApiKey, rateLimit: RATE_LIMIT }, async (req, res) => {
    try {
      res.status(200).json(await answer(req));
    } catch (error) {
      if (error instanceof InvalidRequest) {
        res.status(400).json({ error: 'Invalid request', message: error.message });
        return;
      }
      console.error(`${failure.message ?? failure.error}:`, error);
      res.status(500).json(failure);
    }
  });
}

/** A callable: the account must be in ALLOWED_UIDS, then `answer`. The caller never sees error details. */
function callable<T>(failure: string, answer: (data: unknown) => Promise<T>) {
  return async (request: CallableRequest<unknown>): Promise<T> => {
    await requireCallableAuth(request, parseAllowedUids(allowedUidsParam.value()), CALLABLE_LIMITS);
    try {
      return await answer(request.data);
    } catch (error) {
      if (error instanceof InvalidRequest) throw new HttpsError('invalid-argument', error.message);
      console.error(`${failure}:`, error);
      throw new HttpsError('internal', failure);
    }
  };
}

const recommendFor = (data: unknown): Promise<RecommendationResponse> =>
  new RecommendationEngine().generateRecommendation(parseRecommendationRequest(data));

const ideasFor = (data: unknown): Promise<IdeaGenerationResponse> =>
  new RecommendationEngine().generateIdeas(parseIdeasRequest(data).type);

/**
 * HTTP endpoint for generating recommendations
 *
 * POST /recommend
 * Headers: Authorization: Bearer <API_KEY>
 * Body: { topic: string, type?: string, angle?: string, audience?: string }
 *
 * Example:
 * curl -X POST https://REGION-PROJECT.cloudfunctions.net/recommend \
 *   -H "Content-Type: application/json" \
 *   -H "Authorization: Bearer YOUR_API_KEY" \
 *   -d '{"topic": "Biryani", "type": "recipe"}'
 */
export const recommend = onRequest(
  {
    cors: getAllowedOrigins(),
    secrets: [apiKeyParam, geminiApiKey],
    timeoutSeconds: GEMINI_ENDPOINT_TIMEOUT_SECONDS,
  },
  httpEndpoint(
    'POST',
    { error: 'Internal server error', message: 'Failed to generate recommendation' },
    (req) => recommendFor(req.body)
  )
);

/**
 * Callable function for generating recommendations
 * Use with Firebase SDK's httpsCallable(). The account must be in ALLOWED_UIDS. The SDK gives up after
 * 70 seconds by default; a slow answer can take up to two minutes.
 *
 * Example (JavaScript):
 * const functions = getFunctions();
 * const getRecommendation = httpsCallable(functions, 'getRecommendation', { timeout: 120000 });
 * const result = await getRecommendation({ topic: 'Biryani', type: 'recipe' });
 */
export const getRecommendation = onCall<unknown, Promise<RecommendationResponse>>(
  { cors: getAllowedOrigins(), secrets: [geminiApiKey], timeoutSeconds: GEMINI_ENDPOINT_TIMEOUT_SECONDS },
  callable('Failed to generate recommendation', recommendFor)
);

/**
 * HTTP endpoint for generating video ideas
 *
 * POST /ideas
 * Headers: Authorization: Bearer <API_KEY>
 * Body: { type?: string }
 */
export const ideas = onRequest(
  {
    cors: getAllowedOrigins(),
    secrets: [apiKeyParam, geminiApiKey],
    timeoutSeconds: GEMINI_ENDPOINT_TIMEOUT_SECONDS,
  },
  httpEndpoint(
    'POST',
    { error: 'Internal server error', message: 'Failed to generate ideas' },
    (req) => ideasFor(req.body)
  )
);

export const getIdeas = onCall<unknown, Promise<IdeaGenerationResponse>>(
  { cors: getAllowedOrigins(), secrets: [geminiApiKey], timeoutSeconds: GEMINI_ENDPOINT_TIMEOUT_SECONDS },
  callable('Failed to generate ideas', ideasFor)
);

/**
 * POST /generationsSave
 * Body: { type, request, response }
 * Returns: { id, savedAt }
 */
export const generationsSave = onRequest(
  { cors: getAllowedOrigins(), secrets: [apiKeyParam] },
  httpEndpoint('POST', { error: 'Failed to save generation' }, (req) => saveGeneration(parseGenerationRequest(req.body)))
);

/**
 * GET /generationsList
 * Query: ?type=ideas|recommendation (optional)
 * Returns: { generations: [...] }
 */
export const generationsList = onRequest(
  { cors: getAllowedOrigins(), secrets: [apiKeyParam] },
  httpEndpoint('GET', { error: 'Failed to list generations' }, async (req) => ({
    generations: await listGenerations(parseGenerationType(req.query.type)),
  }))
);

/**
 * Health check endpoint
 *
 * GET /health
 */
export const health = onRequest(async (req, res) => {
  if (req.method !== 'GET') {
    res.status(405).json({ error: 'Method not allowed. Use GET.' });
    return;
  }

  res.status(200).json({ status: 'ok', timestamp: new Date().toISOString(), version: '1.0.0' });
});

export type {
  RecommendationRequest,
  RecommendationResponse,
  IdeaGenerationResponse,
  ContentType,
} from './types';
