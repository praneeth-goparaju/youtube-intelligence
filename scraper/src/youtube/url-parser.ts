export interface UrlPattern {
  regex: RegExp;
  type: 'handle' | 'channelId' | 'customUrl' | 'user';
}

const PATH_PATTERNS: UrlPattern[] = [
  { regex: /^\/@([^/]+)/, type: 'handle' },
  { regex: /^\/channel\/(UC[a-zA-Z0-9_-]{22})/, type: 'channelId' },
  { regex: /^\/c\/([^/]+)/, type: 'customUrl' },
  { regex: /^\/user\/([^/]+)/, type: 'user' },
];

/** The readable path of an address. "youtube.com/@name" and a bare "@name" are accepted as well. */
function readPath(address: string): string | null {
  const text = address.trim();
  try {
    if (text.startsWith('@')) return decodeURIComponent(new URL(`https://www.youtube.com/${text}`).pathname);
    return decodeURIComponent(new URL(/^https?:\/\//i.test(text) ? text : `https://${text}`).pathname);
  } catch {
    return null;
  }
}

/**
 * Parse a YouTube channel URL and extract the identifier and type.
 */
export function parseChannelUrl(url: string): { identifier: string; type: UrlPattern['type'] } | null {
  const path = readPath(url);
  if (path === null) return null;
  for (const pattern of PATH_PATTERNS) {
    const match = path.match(pattern.regex);
    if (match) {
      return { identifier: match[1], type: pattern.type };
    }
  }
  return null;
}
