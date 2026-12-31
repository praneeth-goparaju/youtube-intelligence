import * as fs from 'fs';
import * as os from 'os';
import * as path from 'path';
import { generateThumbnailFromTemplates } from '../src/recommendation-core';
import { generateThumbnails } from '../src/thumbnail-gen';

const mockGenerateContent = jest.fn();
jest.mock('@google/genai', () => ({ GoogleGenAI: jest.fn(() => ({ models: { generateContent: mockGenerateContent } })) }));

let folder: string;
beforeEach(() => {
  folder = fs.mkdtempSync(path.join(os.tmpdir(), 'thumbnails-'));
  jest.spyOn(process, 'cwd').mockReturnValue(folder);
  jest.spyOn(console, 'log').mockImplementation(() => {});
  jest.replaceProperty(process, 'env', { ...process.env, GOOGLE_API_KEY: 'test' });
  mockGenerateContent.mockImplementation(async () => ({
    candidates: [{ content: { parts: [{ inlineData: { mimeType: 'image/png', data: 'aW1hZ2U=' } }] } }],
  }));
});
afterEach(() => {
  jest.useRealTimers();
  jest.restoreAllMocks();
  fs.rmSync(folder, { recursive: true });
});

test('a later run keeps the images of the earlier one', async () => {
  jest.useFakeTimers({ now: new Date('2026-12-31T10:00:00Z') });
  const first = await generateThumbnails(generateThumbnailFromTemplates('Biryani', 'recipe'));
  jest.setSystemTime(new Date('2026-12-31T10:00:01Z'));
  const second = await generateThumbnails(generateThumbnailFromTemplates('Dosa', 'recipe'));
  expect(new Set([...first, ...second]).size).toBe(4);
  expect(fs.readdirSync(path.join(folder, 'outputs'))).toHaveLength(4);
});

test('the image model is not asked to write a placeholder', async () => {
  await generateThumbnails(generateThumbnailFromTemplates('Biryani', 'recipe'));
  const prompt = mockGenerateContent.mock.calls[0][0].contents[0].parts[0].text;
  expect(prompt).toContain('"BIRYANI"');
  expect(prompt).not.toContain('Telugu text');
});
