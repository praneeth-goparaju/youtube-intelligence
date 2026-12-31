import { getApps, initializeApp } from 'firebase-admin/app';
import { getFirestore, type Firestore, type Query } from 'firebase-admin/firestore';
import type { Insights, ThumbnailInsights, TitleInsights, TimingInsights, ContentGapInsights } from './types';

/** Connects on first use, so that the command line tool can sign in with its own credentials before. */
export function getDb(): Firestore {
  if (getApps().length === 0) initializeApp();
  return getFirestore();
}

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
    const doc = await getDb().collection('insights').doc(type).get();
    if (doc.exists) {
      return doc.data() as T;
    }
    return null;
  } catch (error) {
    console.warn(`Failed to fetch insight ${type}: ${error instanceof Error ? error.message : error}`);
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
  const docRef = await getDb().collection('generations').add({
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
  let query: Query = getDb().collection('generations')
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
