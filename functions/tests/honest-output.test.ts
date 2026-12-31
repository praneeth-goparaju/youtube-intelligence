/** What the API says must match what the insights measured, and one bad field must not waste a paid answer. */
import { RecommendationEngine } from '../src/engine';
import { getAllInsights } from '../src/firebase';
import { generateWithGemini } from '../src/gemini';
import {
  buildContext, buildIdeasContext, generateFromTemplates, generateIdeasFromTemplates, generatePrediction,
  generateTitlesFromTemplates, getPostingRecommendation, sanitizeInput,
} from '../src/recommendation-core';
import { formatRecommendation } from '../src/formatter';
import type { Insights, TimingInsights } from '../src/types';

jest.mock('../src/firebase', () => ({ getAllInsights: jest.fn() }));
jest.mock('../src/gemini', () => ({ generateWithGemini: jest.fn() }));

// The shape that insights/src/recommender_bridge.py writes.
const insights: Insights = {
  titles: {
    generatedAt: 'test', basedOnVideos: 200,
    winningPatterns: [{ pattern: 'question', lift: 2.5, sampleSize: 65, examples: [] }],
  },
  contentGaps: {
    generatedAt: 'test',
    highOpportunity: [
      { topic: 'cooking/millet dosa', niche: 'cooking', subNiche: 'millet dosa', avgViewsPerSubscriber: 2.21, videoCount: 5, opportunityScore: 100 },
      { topic: 'travel', niche: 'travel', subNiche: '', avgViewsPerSubscriber: 1.4, videoCount: 9, opportunityScore: 38 },
    ],
    saturatedTopics: [{ topic: 'cooking/biryani', niche: 'cooking', subNiche: 'biryani', competition: 'high' }],
    keywordGaps: { highValueKeywords: [{ keyword: 'millet', avgViewsPerSubscriber: 2, viewsMultiplier: 3.12, usageCount: 5, usageRate: 2 }] },
  },
};
const template = generateFromTemplates('Biryani', 'recipe', undefined, 'Telugu audience', {}, null);
const answer = { ...template, titles: { ...template.titles, primary: { ...template.titles.primary, combined: 'Title from Gemini' } } };
const idea = { topic: 'Millet dosa', angle: 'Simple', whyItWorks: 'Demand', opportunityScore: 85, suggestedType: 'recipe', keywords: ['millet'] };

beforeEach(() => {
  jest.mocked(getAllInsights).mockResolvedValue(insights);
  jest.spyOn(console, 'error').mockImplementation(() => {});
  jest.spyOn(console, 'warn').mockImplementation(() => {});
});
afterEach(() => jest.restoreAllMocks());

async function recommend(data: unknown) {
  jest.mocked(generateWithGemini).mockResolvedValue(JSON.stringify(data));
  return new RecommendationEngine().generateRecommendation({ topic: 'Biryani' });
}

describe('names and scales', () => {
  test('views per subscriber are never called views', () => {
    const context = buildIdeasContext(insights);
    expect(context).toContain('cooking/millet dosa (opportunity: 100 of 100, 2.2 views per subscriber, videos: 5)');
    expect(context).not.toMatch(/avg views/);
  });

  test('a title pattern shows how much more often top videos use it', () => {
    expect(buildIdeasContext(insights)).toContain('question (2.5x as common in top videos)');
    expect(buildContext(insights)).toContain('question (2.5x as common in top videos)');
  });

  test('a pattern saved before the lift had a name still prints', () => {
    const old = { titles: { generatedAt: 'test', basedOnVideos: 1, winningPatterns: [{ pattern: 'question', avgViews: 2.5, sampleSize: 3, examples: [] }] } };
    expect(buildIdeasContext(old as never)).toContain('- question');
    expect(buildIdeasContext(old as never)).not.toMatch(/undefined|NaN/);
  });

  test('ideas from the template name the topic and explain the score', () => {
    const [first] = generateIdeasFromTemplates('recipe', insights);
    expect(first.topic).toBe('millet dosa');
    expect(first.opportunityScore).toBe(100);
    expect(first.whyItWorks).toBe('Opportunity score of 100 out of 100: only 5 existing videos, with 2.2 views per subscriber on average.');
  });
});

describe('topics from the insights', () => {
  test.each(['Hyderabadi Biryani', 'biryani at home', 'BIRYANI'])('%s is recognised as saturated', (topic) => {
    expect(generatePrediction(topic, 'recipe', insights, 'v1').riskFactors.join()).toContain('saturated');
  });

  test('a rare topic is recognised as an opportunity', () => {
    expect(generatePrediction('Crispy Millet Dosa', 'recipe', insights, 'v1').positiveFactors.join()).toContain('high opportunity');
    expect(generatePrediction('Travel to Araku', 'vlog', insights, 'v1').positiveFactors.join()).toContain('high opportunity');
  });

  test.each(['Traveller stories', 'Plain dosa', 'Food in Hyderabad'])('%s only looks similar', (topic) => {
    const { positiveFactors, riskFactors } = generatePrediction(topic, 'recipe', insights, 'v1');
    expect([...positiveFactors, ...riskFactors].join()).not.toMatch(/saturated|high opportunity/);
  });
});

describe('posting time', () => {
  const timing = (bestTimes: TimingInsights['bestTimes']): Insights => ({ timing: { generatedAt: 'test', basedOnVideos: 46, bestTimes } });
  const byDayOfWeek = [
    { day: 'Sunday', avgViewsPerSubscriber: 3, multiplier: 1.7, videoCount: 12 },
    { day: 'Tuesday', avgViewsPerSubscriber: 2, multiplier: 1.1, videoCount: 20 },
  ];
  const byHourIST = [{ hour: 6, avgViewsPerSubscriber: 3, multiplier: 1.8, videoCount: 9 }];

  test('a measured slot is given with its own number of videos', () => {
    const posting = getPostingRecommendation(timing({ byDayOfWeek, byHourIST, optimal: { day: 'Sunday', hourIST: 18, multiplier: 2.3, videoCount: 24 } }));
    expect(posting.bestDay).toBe('Sunday');
    expect(posting.bestTime).toBe('18:00 IST');
    expect(posting.reasoning).toBe('24 videos published on Sunday at 18:00 IST did 2.3x as well as the average video');
  });

  test('without a measured slot, day and hour are two separate findings', () => {
    const insights = timing({ byDayOfWeek, byHourIST, optimal: {} });
    const posting = getPostingRecommendation(insights);
    expect(posting.bestDay).toBe('Sunday');
    expect(posting.bestTime).toBe('6:00 IST');
    expect(posting.reasoning).toContain('Sunday did 1.7x');
    expect(posting.reasoning).toContain('6:00 IST did 1.8x');
    expect(posting.reasoning).toContain('measured separately');
    expect(posting.reasoning).not.toMatch(/3\.\d+x/);
    expect(buildContext(insights)).toContain('BEST POSTING DAY: Sunday (1.7x');
    expect(buildContext(insights)).toContain('BEST POSTING HOUR: 6:00 IST (1.8x');
    expect(buildContext(insights)).not.toContain('OPTIMAL POSTING');
  });

  test('a slot saved by an older version was never measured and is not used', () => {
    const old = timing({ byDayOfWeek, byHourIST, optimal: { day: 'Sunday', hourIST: 6, multiplier: 3.06 } as never });
    expect(getPostingRecommendation(old).reasoning).not.toContain('3.1x');
  });
});

describe('incomplete answers from Gemini', () => {
  test('null in an optional field keeps the whole answer', async () => {
    const thumbnail = structuredClone(template.thumbnail) as any;
    thumbnail.elements.graphics.borderColor = null;
    thumbnail.elements.graphics.arrowPointTo = null;
    thumbnail.elements.text.secondary = null;
    const response = await recommend({ ...answer, thumbnail });
    expect(response.metadata.fallbackUsed).toBe(false);
    expect(response.metadata.templateSections).toBeUndefined();
    expect(response.titles.primary.combined).toBe('Title from Gemini');
    expect(() => formatRecommendation(response)).not.toThrow();
  });

  test('one unusable section is replaced and named, the others stay', async () => {
    const response = await recommend({ ...answer, production: { optimalDuration: 5 }, tags: { primary: ['from gemini'], telugu: [3] } });
    expect(response.metadata.fallbackUsed).toBe(false);
    expect(response.metadata.templateSections).toEqual(['production', 'Telugu tags']);
    expect(response.titles.primary.combined).toBe('Title from Gemini');
    expect(response.tags.primary).toEqual(['from gemini']);
    expect(response.tags.telugu).toEqual(template.tags.telugu);
    expect(response.production).toEqual(template.production);
  });

  test('an unusable idea is dropped, the others stay', async () => {
    jest.mocked(generateWithGemini).mockResolvedValue(JSON.stringify({ ideas: [idea, { ...idea, opportunityScore: 140 }, null, { ...idea, topic: 'Ragi', suggestedType: 'vlog' }] }));
    const response = await new RecommendationEngine().generateIdeas('recipe');
    expect(response.metadata.fallbackUsed).toBe(false);
    expect(response.ideas).toEqual([idea]);
  });
});

describe('text from the user', () => {
  test('line breaks and tabs become spaces', () => {
    expect(sanitizeInput('Chicken\nBiryani\tat home\r\n', 200)).toBe('Chicken Biryani at home');
  });

  test.each(["Earn $$$ Online", "Rs $' tips", 'A $& B', '{modifier} test'])('%s appears unchanged in template titles', (topic) => {
    for (const type of ['recipe', 'vlog', 'tutorial', 'review', 'challenge'] as const) {
      const { primary, alternatives } = generateTitlesFromTemplates(topic, type, 'Easy $1');
      for (const title of [primary, ...alternatives]) {
        expect(title.combined).toContain(topic);
        expect(title.combined.replaceAll(topic, '')).not.toMatch(/\{\w+\}/);
      }
    }
  });
});
