import type {
  ContentType, TitleSuggestion, TitleRecommendations, ThumbnailRecommendation,
  TextElement, PerformancePrediction, ProductionToolkit, VideoIdea,
  PostingSlot,
} from './types';

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

export function isContentType(value: unknown): value is ContentType {
  return value === 'recipe' || value === 'vlog' || value === 'tutorial' || value === 'review' || value === 'challenge';
}

export function isStringArray(value: unknown): value is string[] {
  return Array.isArray(value) && value.every((item: unknown) => typeof item === 'string');
}

/** Gemini often answers null for a field that does not apply. Drop those, so they count as left out. */
export function withoutNulls(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(withoutNulls);
  if (!isRecord(value)) return value;
  return Object.fromEntries(
    Object.entries(value).filter(([, field]) => field !== null).map(([key, field]) => [key, withoutNulls(field)])
  );
}

function hasStrings(value: Record<string, unknown>, ...keys: string[]): boolean {
  return keys.every((key) => typeof value[key] === 'string');
}

function optionalString(value: unknown): boolean {
  return value === undefined || typeof value === 'string';
}

function optionalBoolean(value: unknown): boolean {
  return value === undefined || typeof value === 'boolean';
}

function isNonnegativeNumber(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0;
}

function isHexColor(value: unknown): boolean {
  return typeof value === 'string' && /^#(?:[0-9a-f]{3}|[0-9a-f]{6})$/i.test(value);
}

function isTitle(value: unknown): value is TitleSuggestion {
  return isRecord(value) && hasStrings(value, 'combined', 'reasoning') &&
    optionalString(value.english) && optionalString(value.telugu) &&
    ['below-average', 'average', 'above-average', 'high'].some((ctr) => ctr === value.predictedCTR);
}

export function isTitles(value: unknown): value is TitleRecommendations {
  return isRecord(value) && isTitle(value.primary) &&
    Array.isArray(value.alternatives) && value.alternatives.every(isTitle);
}

function isTextElement(value: unknown): value is TextElement {
  return isRecord(value) && hasStrings(value, 'content', 'position', 'color') &&
    isHexColor(value.color) && optionalString(value.style) && optionalString(value.language);
}

export function isThumbnail(value: unknown): value is ThumbnailRecommendation {
  if (!isRecord(value) || !isRecord(value.layout) || !hasStrings(value.layout, 'type', 'description') ||
      !isRecord(value.elements) || !isRecord(value.colors)) return false;
  const { face, mainVisual, text, graphics } = value.elements;
  return isRecord(face) && hasStrings(face, 'expression', 'position', 'size') &&
    typeof face.required === 'boolean' && typeof face.eyeContact === 'boolean' &&
    isRecord(mainVisual) && hasStrings(mainVisual, 'type', 'position') &&
    optionalBoolean(mainVisual.showSteam) && optionalBoolean(mainVisual.garnished) &&
    isRecord(text) && isTextElement(text.primary) &&
    (text.secondary === undefined || isTextElement(text.secondary)) &&
    isRecord(graphics) && typeof graphics.addArrow === 'boolean' && typeof graphics.addBorder === 'boolean' &&
    optionalString(graphics.arrowPointTo) && optionalString(graphics.borderColor) &&
    isHexColor(value.colors.background) && isHexColor(value.colors.accent) && isHexColor(value.colors.text) &&
    (value.referenceExamples === undefined || (Array.isArray(value.referenceExamples) &&
      value.referenceExamples.every((item: unknown) => isRecord(item) && hasStrings(item, 'videoId', 'reason'))));
}

export function isPrediction(value: unknown): value is PerformancePrediction {
  if (!isRecord(value) || !isRecord(value.expectedViewRange)) return false;
  const { low, medium, high } = value.expectedViewRange;
  return isNonnegativeNumber(low) && isNonnegativeNumber(medium) && isNonnegativeNumber(high) &&
    low <= medium && medium <= high && ['low', 'medium', 'high'].some((confidence) => confidence === value.confidence) &&
    isStringArray(value.positiveFactors) && isStringArray(value.riskFactors);
}

export function isProduction(value: unknown): value is ProductionToolkit {
  return isRecord(value) && hasStrings(value, 'optimalDuration', 'pinnedComment', 'seoDescription', 'endScreenScript') &&
    Array.isArray(value.hookScript) && value.hookScript.every((line: unknown) =>
      isRecord(line) && hasStrings(line, 'visual', 'dialogue', 'duration')) &&
    Array.isArray(value.segments) && value.segments.every((segment: unknown) =>
      isRecord(segment) && hasStrings(segment, 'startTime', 'endTime', 'title', 'description') && optionalString(segment.tips)) &&
    Array.isArray(value.shotList) && value.shotList.every((shot: unknown) =>
      isRecord(shot) && hasStrings(shot, 'type', 'description', 'timing'));
}

function isVideoIdea(value: unknown): value is VideoIdea {
  return isRecord(value) && hasStrings(value, 'topic', 'angle', 'whyItWorks') &&
    isNonnegativeNumber(value.opportunityScore) && value.opportunityScore >= 1 && value.opportunityScore <= 100 &&
    isContentType(value.suggestedType) && isStringArray(value.keywords);
}

/** Keep the usable ideas. Throws when there is none. */
export function parseIdeas(value: unknown, type?: ContentType): VideoIdea[] {
  const ideas: unknown[] = isRecord(value) && Array.isArray(value.ideas) ? value.ideas : [];
  const usable = ideas.filter(isVideoIdea).filter((idea) => !type || idea.suggestedType === type);
  if (usable.length === 0) throw new Error('Invalid ideas in AI response');
  if (usable.length < ideas.length) console.warn(`Dropped ${ideas.length - usable.length} unusable ideas from the AI response`);
  return usable;
}

/**
 * True for a posting slot that was measured. Older insights multiplied the best day by the best hour,
 * which nobody measured; those have no videoCount.
 */
export function isOptimalTiming(value: unknown): value is PostingSlot {
  return isRecord(value) && typeof value.day === 'string' &&
    ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'].includes(value.day) &&
    typeof value.hourIST === 'number' && Number.isInteger(value.hourIST) && value.hourIST >= 0 && value.hourIST < 24 &&
    isNonnegativeNumber(value.multiplier) && isNonnegativeNumber(value.videoCount) && optionalString(value.description);
}

/** Return the section, or the fallback when it is missing or unusable. The names of unusable ones go into replaced. */
export function parseSection<T>(
  value: unknown, fallback: T, valid: (value: unknown) => value is T, name: string, replaced: string[]
): T {
  if (value === undefined) return fallback;
  if (valid(value)) return value;
  console.warn(`Unusable ${name} in AI response, using the template instead`);
  replaced.push(name);
  return fallback;
}

export function cleanJsonResponse(text: string): string {
  let cleaned = text.trim();
  while (cleaned.startsWith('```')) {
    cleaned = cleaned.slice(3).replace(/^[a-z][\w-]*(?=\s|[\[{])/i, '').trimStart();
  }
  while (cleaned.endsWith('```')) cleaned = cleaned.slice(0, -3).trimEnd();
  return cleaned.trim();
}
