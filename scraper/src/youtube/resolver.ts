import { callYoutube } from './client.js';
import { ResolvedChannel } from '../types/index.js';
import { logger } from '../utils/logger.js';
import { parseChannelUrl } from './url-parser.js';

async function findChannelId(filter: { forHandle: string } | { forUsername: string }): Promise<string | undefined> {
  const { items } = await callYoutube(1, (youtube) => youtube.channels.list({ part: ['id'], ...filter }));
  return items?.[0]?.id ?? undefined;
}

export async function resolveChannelUrl(url: string): Promise<ResolvedChannel> {
  const parsed = parseChannelUrl(url);

  if (!parsed) {
    throw new Error(`Unable to parse channel URL: ${url}`);
  }

  const { identifier, type } = parsed;

  if (type === 'channelId') {
    return { channelId: identifier, resolvedFrom: type, quotaCost: 0 };
  }

  const channelId = await findChannelId(type === 'user' ? { forUsername: identifier } : { forHandle: identifier });

  if (type === 'customUrl') {
    if (!channelId) {
      // A search would return some channel with a similar name, and its videos would be stored as this one's.
      throw new Error(
        `YouTube cannot look up /c/${identifier}, and no channel has the handle @${identifier}. ` +
        'Open the channel in a browser and enter its @handle or /channel/ address in channels.json'
      );
    }
    logger.warn(`/c/${identifier} was looked up as @${identifier}. Check that the channel title below is the right one`);
  } else if (!channelId) {
    throw new Error(`Channel not found for ${type === 'handle' ? `handle: @${identifier}` : `username: ${identifier}`}`);
  }

  return { channelId, resolvedFrom: type, quotaCost: 1 };
}
