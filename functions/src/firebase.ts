import { getApps, initializeApp } from 'firebase-admin/app';
import { getFirestore, type Query } from 'firebase-admin/firestore';
import type { Insights, ThumbnailInsights, TitleInsights, TimingInsights, ContentGapInsights } from './types';

if (getApps().length === 0) {
  initializeApp();
}

const db = getFirestore();

export async function getAllInsights(): Promise<Insights> {
  const insights: Insights = {};

  try {
    const [thumbnails, titles, timing, contentGaps] = await Promise.all([
      getInsightDocument<ThumbnailInsights>('thumbnails'),
      getInsightDocument<TitleInsights>('titles'),
      getInsightDocument<TimingInsights>('timing'),
      getInsightDocument<ContentGapInsights>('contentGaps'),
    ]);

    if (thumbnails) insights.thumbnails = thumbnails;
    if (titles) insights.titles = titles;
    if (timing) insights.timing = timing;
    if (contentGaps) insights.contentGaps = contentGaps;
  } catch (error) {
    console.error('Error fetching insights:', error);
  }

  return insights;
}

async function getInsightDocument<T>(type: string): Promise<T | null> {
  try {
    const doc = await db.collection('insights').doc(type).get();
    if (doc.exists) {
      return doc.data() as T;
    }
    return null;
  } catch (error) {
    console.warn(`Failed to fetch insight: ${type}`, error);
    return null;
  }
}

export async function hasInsights(): Promise<boolean> {
  try {
    const snapshot = await db.collection('insights').limit(1).get();
    return !snapshot.empty;
  } catch {
    return false;
  }
}

export async function getInsightsVersion(): Promise<string | null> {
  try {
    const doc = await db.collection('insights').doc('thumbnails').get();
    if (doc.exists) {
      const data = doc.data();
      return data?.generatedAt || null;
    }
    return null;
  } catch {
    return null;
  }
}

export interface GenerationDoc {
  type: 'ideas' | 'recommendation';
  request: Record<string, unknown>;
  response: Record<string, unknown>;
  savedAt: string;
}

export async function saveGeneration(data: {
  type: 'ideas' | 'recommendation';
  request: Record<string, unknown>;
  response: Record<string, unknown>;
}): Promise<{ id: string; savedAt: string }> {
  const savedAt = new Date().toISOString();
  const docRef = await db.collection('generations').add({
    type: data.type,
    request: data.request,
    response: data.response,
    savedAt,
  });
  return { id: docRef.id, savedAt };
}

/**
 * List generations, newest first
 */
export async function listGenerations(
  type?: 'ideas' | 'recommendation',
  limit = 50
): Promise<Array<{ id: string } & GenerationDoc>> {
  let query: Query = db.collection('generations')
    .orderBy('savedAt', 'desc')
    .limit(limit);

  if (type) {
    query = query.where('type', '==', type);
  }

  const snapshot = await query.get();
  return snapshot.docs.map((doc) => ({
    id: doc.id,
    ...(doc.data() as GenerationDoc),
  }));
}
