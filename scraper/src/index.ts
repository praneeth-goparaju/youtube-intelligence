import { validateConfig } from './config.js';
import { runScraper } from './scraper/index.js';
import { logger } from './utils/logger.js';

async function main(): Promise<void> {
  try {
    validateConfig();

    const updateMode = process.argv.includes('--update');
    const refreshMode = process.argv.includes('--refresh');
    const ignoreQuota = process.argv.includes('--ignore-quota');

    await runScraper({ updateMode, refreshMode, ignoreQuota });
  } catch (error) {
    logger.error(`Fatal error: ${(error as Error).message}`);
    process.exit(1);
  }
}

main();
