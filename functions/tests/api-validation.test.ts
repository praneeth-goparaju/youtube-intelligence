import { EventEmitter } from 'events';
import express from 'express';
import type { AddressInfo } from 'net';
import { recommend, ideas, getRecommendation, getIdeas, generationsSave, generationsList } from '../src/index';
import { GEMINI_DEADLINE_MS } from '../src/gemini';
import { getAllInsights, saveGeneration, listGenerations } from '../src/firebase';

jest.mock('../src/firebase', () => ({
  getAllInsights: jest.fn(async () => ({})),
  saveGeneration: jest.fn(async () => ({ id: 'saved', savedAt: '2026-01-01' })),
  listGenerations: jest.fn(async () => []),
}));
jest.mock('../src/rate-limiter', () => ({
  checkRateLimit: jest.fn(async () => ({ allowed: true, remaining: 99 })),
}));

async function request(handler: typeof recommend, body: unknown, method = 'POST', query: unknown = {}) {
  const events = new EventEmitter();
  const response = Object.assign(events, {
    statusCode: 200,
    body: undefined as unknown,
    setHeader: jest.fn(),
    status(code: number) { this.statusCode = code; return this; },
    json(value: unknown) { this.body = value; events.emit('finish'); return this; },
  });
  await handler({ method, headers: { authorization: 'Bearer test-key' }, body, query } as never, response as never);
  return response;
}

beforeEach(() => {
  process.env.RECOMMEND_API_KEY = 'test-key';
  process.env.ALLOWED_UIDS = 'test-user, second-user';
  jest.clearAllMocks();
  jest.spyOn(console, 'error').mockImplementation(() => {});
  jest.spyOn(console, 'log').mockImplementation(() => {});
  jest.spyOn(console, 'warn').mockImplementation(() => {});
});
afterEach(() => jest.restoreAllMocks());

test.each([null, [], { topic: 123 }, { topic: 'Biryani', angle: {} }, { topic: 'Biryani', audience: [] }, { topic: 'Biryani', type: false }])('HTTP rejects malformed recommendation %j', async (body) => {
  expect((await request(recommend, body)).statusCode).toBe(400);
  expect(getAllInsights).not.toHaveBeenCalled();
});

test.each([null, [], { type: 0 }, { type: 'invalid' }])('HTTP rejects malformed ideas %j', async (body) => {
  expect((await request(ideas, body)).statusCode).toBe(400);
  expect(getAllInsights).not.toHaveBeenCalled();
});

test.each([{ topic: 'Biryani', angle: {} }])('callable rejects malformed recommendation %j', async (data) => {
  await expect(getRecommendation.run({ data, auth: { uid: 'test-user' } } as never)).rejects.toMatchObject({ code: 'invalid-argument' });
});

test.each([{ type: false }])('callable rejects malformed ideas %j', async (data) => {
  await expect(getIdeas.run({ data, auth: { uid: 'test-user' } } as never)).rejects.toMatchObject({ code: 'invalid-argument' });
});

test.each([null, { type: 'ideas', request: [], response: {} }, { type: 'ideas', request: {}, response: 'invalid' }])('save rejects malformed generation %j', async (body) => {
  expect((await request(generationsSave, body)).statusCode).toBe(400);
  expect(saveGeneration).not.toHaveBeenCalled();
});

test.each([{ type: 'invalid' }, { type: ['ideas', 'recommendation'] }])('list rejects malformed filter %j', async (query) => {
  expect((await request(generationsList, undefined, 'GET', query)).statusCode).toBe(400);
  expect(listGenerations).not.toHaveBeenCalled();
});

test('valid recommendation still reaches the engine', async () => {
  expect((await request(recommend, { topic: 'Biryani' })).statusCode).toBe(200);
  expect(getAllInsights).toHaveBeenCalled();
});

test('every endpoint that calls Gemini has time left for the template answer', () => {
  for (const endpoint of [recommend, ideas, getRecommendation, getIdeas]) {
    expect(Number(endpoint.__endpoint.timeoutSeconds) * 1000).toBeGreaterThanOrEqual(GEMINI_DEADLINE_MS + 10_000);
  }
});

test.each([
  ['getRecommendation', getRecommendation, { topic: 'Biryani' }], ['getIdeas', getIdeas, {}],
] as const)('%s refuses a signed-in account that is not on the list', async (_name, callable, data) => {
  await expect(callable.run({ data, auth: { uid: 'stranger' } } as never)).rejects.toMatchObject({ code: 'permission-denied' });
  expect(getAllInsights).not.toHaveBeenCalled();
  await callable.run({ data, auth: { uid: 'second-user' } } as never);
  expect(getAllInsights).toHaveBeenCalled();
});

test.each([['getRecommendation', getRecommendation], ['getIdeas', getIdeas]] as const)('%s answers no website that is not configured', async (_name, callable) => {
  const server = express().all('/', (req, res) => { void callable(req as never, res as never); }).listen(0, '127.0.0.1');
  try {
    await new Promise((resolve) => server.once('listening', resolve));
    const response = await fetch(`http://127.0.0.1:${(server.address() as AddressInfo).port}`, {
      method: 'OPTIONS', headers: { origin: 'https://unknown.example', 'access-control-request-method': 'POST' },
    });
    expect(response.headers.get('access-control-allow-origin')).toBeNull();
  } finally {
    server.closeAllConnections();
    server.close();
  }
});

test('without a list of accounts the callables refuse everybody', async () => {
  process.env.ALLOWED_UIDS = '';
  await expect(getIdeas.run({ data: {}, auth: { uid: 'test-user' } } as never)).rejects.toMatchObject({ code: 'permission-denied' });
});

test('each endpoint binds only the secrets it needs', () => {
  for (const endpoint of [recommend, ideas]) {
    expect(endpoint.__endpoint.secretEnvironmentVariables).toEqual([{ key: 'RECOMMEND_API_KEY' }, { key: 'GOOGLE_API_KEY' }]);
  }
  for (const endpoint of [getRecommendation, getIdeas]) {
    expect(endpoint.__endpoint.secretEnvironmentVariables).toEqual([{ key: 'GOOGLE_API_KEY' }]);
  }
  for (const endpoint of [generationsSave, generationsList]) {
    expect(endpoint.__endpoint.secretEnvironmentVariables).toEqual([{ key: 'RECOMMEND_API_KEY' }]);
  }
});
