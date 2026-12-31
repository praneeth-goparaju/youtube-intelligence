import type { Firestore } from 'firebase-admin/firestore';
import { getStorage } from 'firebase-admin/storage';
import { deleteThumbnailFiles, ThumbnailToDelete } from '../src/scraper/thumbnail-cleanup.js';
import { COLORS, askConfirmation, initFirebase, log } from './shared.js';

async function findShortsWithThumbnails(db: Firestore): Promise<ThumbnailToDelete[]> {
  const channelsSnapshot = await db.collection('channels').get();
  const results: ThumbnailToDelete[] = [];

  for (const channelDoc of channelsSnapshot.docs) {
    const channelId = channelDoc.id;
    const videosSnapshot = await db
      .collection('channels')
      .doc(channelId)
      .collection('videos')
      .where('isShort', '==', true)
      .get();

    for (const videoDoc of videosSnapshot.docs) {
      const data = videoDoc.data();
      if (data.thumbnailStoragePath && data.thumbnailStoragePath !== '') {
        results.push({
          channelId,
          videoId: videoDoc.id,
          thumbnailStoragePath: data.thumbnailStoragePath,
        });
      }
    }
  }

  return results;
}

async function main(): Promise<void> {
  console.log('\n' + '='.repeat(60));
  console.log('  YouTube Intelligence System - Delete Short Thumbnails');
  console.log('='.repeat(60) + '\n');

  try {
    const db = initFirebase();
    const bucket = getStorage().bucket();

    log('Scanning for shorts with thumbnails...', COLORS.cyan);
    const shorts = await findShortsWithThumbnails(db);

    if (shorts.length === 0) {
      log('No shorts with thumbnails found.', COLORS.yellow);
      process.exit(0);
    }

    const uniqueChannels = new Set(shorts.map((s) => s.channelId));

    log(`Found ${shorts.length} short(s) with thumbnails across ${uniqueChannels.size} channel(s).`, COLORS.cyan);
    log('', COLORS.reset);
    log('This will:', COLORS.yellow);
    log('  1. Delete thumbnail files from Firebase Storage', COLORS.yellow);
    log('  2. Clear thumbnailStoragePath in Firestore video documents', COLORS.yellow);
    log('', COLORS.reset);

    const confirmed = await askConfirmation('Proceed with deletion?');

    if (!confirmed) {
      log('\nOperation cancelled.', COLORS.yellow);
      process.exit(0);
    }

    log('\nDeleting thumbnail files from Storage...', COLORS.cyan);
    const { deleted, failed } = await deleteThumbnailFiles(shorts, async (storagePath) => {
      await bucket.file(storagePath).delete();
    });
    const storageDeleted = deleted.length;
    const storageErrors = failed.length;
    for (const { thumbnail, error } of failed) {
      const message = error instanceof Error ? error.message : String(error);
      log(`  Failed to delete ${thumbnail.thumbnailStoragePath}: ${message}`, COLORS.red);
    }

    log('\nClearing thumbnailStoragePath in Firestore...', COLORS.cyan);
    const BATCH_SIZE = 500;
    let firestoreUpdated = 0;

    for (let i = 0; i < deleted.length; i += BATCH_SIZE) {
      const chunk = deleted.slice(i, i + BATCH_SIZE);
      const batch = db.batch();

      for (const entry of chunk) {
        const ref = db
          .collection('channels')
          .doc(entry.channelId)
          .collection('videos')
          .doc(entry.videoId);
        batch.update(ref, { thumbnailStoragePath: '' });
      }

      await batch.commit();
      firestoreUpdated += chunk.length;
      log(`  Firestore: ${firestoreUpdated}/${deleted.length} updated`, COLORS.cyan);
    }

    log('', COLORS.reset);
    log('='.repeat(40), COLORS.reset);
    log(`Storage files deleted: ${storageDeleted}`, COLORS.green);
    if (storageErrors > 0) {
      log(`Storage errors: ${storageErrors}`, COLORS.red);
    }
    log(`Firestore paths cleared: ${firestoreUpdated}`, COLORS.green);
    if (storageErrors > 0) process.exitCode = 1;
  } catch (error) {
    log(`\nError: ${(error as Error).message}`, COLORS.red);
    process.exit(1);
  }

  console.log('\n' + '='.repeat(60) + '\n');
  process.exit(process.exitCode ?? 0);
}

main();
