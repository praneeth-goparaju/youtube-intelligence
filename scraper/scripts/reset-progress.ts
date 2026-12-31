import { COLORS, askConfirmation, initFirebase, log } from './shared.js';

async function getProgressCount(): Promise<number> {
  const db = initFirebase();
  const snapshot = await db.collection('scrape_progress').count().get();
  return snapshot.data().count;
}

async function deleteAllProgress(): Promise<number> {
  const db = initFirebase();
  const snapshot = await db.collection('scrape_progress').get();

  if (snapshot.empty) {
    return 0;
  }

  const BATCH_LIMIT = 500;
  const docs = snapshot.docs;
  for (let i = 0; i < docs.length; i += BATCH_LIMIT) {
    const chunk = docs.slice(i, i + BATCH_LIMIT);
    const batch = db.batch();
    chunk.forEach((doc) => batch.delete(doc.ref));
    await batch.commit();
  }

  return snapshot.size;
}

async function main(): Promise<void> {
  console.log('\n' + '='.repeat(60));
  console.log('  YouTube Intelligence System - Reset Progress');
  console.log('='.repeat(60) + '\n');

  try {
    const count = await getProgressCount();

    if (count === 0) {
      log('No progress records found.', COLORS.yellow);
      process.exit(0);
    }

    log(`Found ${count} progress record(s).`, COLORS.cyan);
    log('', COLORS.reset);
    log('WARNING: This will delete all scrape progress records.', COLORS.yellow);
    log('The scraper will start fresh on the next run.', COLORS.yellow);
    log('', COLORS.reset);

    const confirmed = await askConfirmation('Are you sure you want to reset all progress?');

    if (!confirmed) {
      log('\nOperation cancelled.', COLORS.yellow);
      process.exit(0);
    }

    log('\nDeleting progress records...', COLORS.cyan);
    const deleted = await deleteAllProgress();
    log(`\nDeleted ${deleted} progress record(s).`, COLORS.green);
    log('Progress has been reset. Run "npm start" to start fresh.', COLORS.green);
  } catch (error) {
    log(`\nError: ${(error as Error).message}`, COLORS.red);
    process.exit(1);
  }

  console.log('\n' + '='.repeat(60) + '\n');
  process.exit(0);
}

main();
