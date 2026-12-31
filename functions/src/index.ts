import { onRequest, onCall, HttpsError } from 'firebase-functions/v2/https';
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
import { saveGeneration as saveGen, listGenerations as listGens } from './firebase';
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
  withHttpGuards({ method: 'POST', getApiKey, rateLimit: RATE_LIMIT }, async (req, res) => {
    try {
      const request = parseRecommendationRequest(req.body);
      const engine = new RecommendationEngine();
      const recommendation = await engine.generateRecommendation(request);

      res.status(200).json(recommendation);
    } catch (error) {
      if (error instanceof InvalidRequest) {
        res.status(400).json({ error: 'Invalid request', message: error.message });
        return;
      }
      console.error('Recommendation error:', error);
      res.status(500).json({
        error: 'Internal server error',
        message: 'Failed to generate recommendation',  // Don't leak internal error details
      });
    }
  })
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
  async (request) => {
    await requireCallableAuth(request, parseAllowedUids(allowedUidsParam.value()), CALLABLE_LIMITS);

    try {
      const input = parseRecommendationRequest(request.data);
      const engine = new RecommendationEngine();
      return await engine.generateRecommendation(input);
    } catch (error) {
      if (error instanceof InvalidRequest) throw new HttpsError('invalid-argument', error.message);
      console.error('Recommendation error:', error);
      throw new HttpsError(
        'internal',
        'Failed to generate recommendation'  // Don't leak internal error details
      );
    }
  }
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
  withHttpGuards({ method: 'POST', getApiKey, rateLimit: RATE_LIMIT }, async (req, res) => {
    try {
      const { type } = parseIdeasRequest(req.body);
      const engine = new RecommendationEngine();
      const response = await engine.generateIdeas(type);
      res.status(200).json(response);
    } catch (error) {
      if (error instanceof InvalidRequest) {
        res.status(400).json({ error: 'Invalid request', message: error.message });
        return;
      }
      console.error('Ideas generation error:', error);
      res.status(500).json({
        error: 'Internal server error',
        message: 'Failed to generate ideas',
      });
    }
  })
);

export const getIdeas = onCall<unknown, Promise<IdeaGenerationResponse>>(
  { cors: getAllowedOrigins(), secrets: [geminiApiKey], timeoutSeconds: GEMINI_ENDPOINT_TIMEOUT_SECONDS },
  async (request) => {
    await requireCallableAuth(request, parseAllowedUids(allowedUidsParam.value()), CALLABLE_LIMITS);

    try {
      const { type } = parseIdeasRequest(request.data);
      const engine = new RecommendationEngine();
      return await engine.generateIdeas(type);
    } catch (error) {
      if (error instanceof InvalidRequest) throw new HttpsError('invalid-argument', error.message);
      console.error('Ideas generation error:', error);
      throw new HttpsError(
        'internal',
        'Failed to generate ideas'
      );
    }
  }
);

/**
 * POST /generationsSave
 * Body: { type, request, response }
 * Returns: { id, savedAt }
 */
export const generationsSave = onRequest(
  {
    cors: getAllowedOrigins(),
    secrets: [apiKeyParam],
  },
  withHttpGuards({ method: 'POST', getApiKey, rateLimit: RATE_LIMIT }, async (req, res) => {
    try {
      const result = await saveGen(parseGenerationRequest(req.body));
      res.status(200).json(result);
    } catch (error) {
      if (error instanceof InvalidRequest) {
        res.status(400).json({ error: 'Invalid request', message: error.message });
        return;
      }
      console.error('Save generation error:', error);
      res.status(500).json({ error: 'Failed to save generation' });
    }
  })
);

/**
 * GET /generationsList
 * Query: ?type=ideas|recommendation (optional)
 * Returns: { generations: [...] }
 */
export const generationsList = onRequest(
  {
    cors: getAllowedOrigins(),
    secrets: [apiKeyParam],
  },
  withHttpGuards({ method: 'GET', getApiKey, rateLimit: RATE_LIMIT }, async (req, res) => {
    try {
      const type = parseGenerationType(req.query.type);
      const generations = await listGens(type);
      res.status(200).json({ generations });
    } catch (error) {
      if (error instanceof InvalidRequest) {
        res.status(400).json({ error: 'Invalid request', message: error.message });
        return;
      }
      console.error('List generations error:', error);
      res.status(500).json({ error: 'Failed to list generations' });
    }
  })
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

  try {
    const status = {
      status: 'ok',
      timestamp: new Date().toISOString(),
      version: '1.0.0',
    };

    res.status(200).json(status);
  } catch (error) {
    res.status(500).json({
      status: 'error',
      message: 'Internal server error',
    });
  }
});

export type {
  RecommendationRequest,
  RecommendationResponse,
  IdeaGenerationResponse,
  ContentType,
} from './types';
