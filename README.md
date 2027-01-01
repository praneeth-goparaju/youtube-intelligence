# YouTube Intelligence System

Scrapes YouTube channel data, analyzes thumbnails and titles with Gemini, finds what the best-performing videos have in common, and recommends titles, thumbnails and posting times for new videos. It works with channels in any language.

| Phase | Directory | What it does |
|-------|-----------|--------------|
| 1. Scraper | `scraper/` (TypeScript) | Collects channel and video data from the YouTube Data API v3 into Firestore, thumbnails into Storage |
| 2. Analyzer | `analyzer/` (Python) | Gemini 3.5 Flash-Lite analysis of each thumbnail and of each title + description, in sync or Batch API mode |
| 3. Insights | `insights/` (Python) | Per-content-type profiles comparing all videos with the top 10% by views per subscriber (compared with videos of the same age), plus content gaps |
| 4. Recommender | `functions/` (TypeScript) | Recommendations and video ideas from the insights, as a CLI and as Firebase Functions |

Each phase reads the previous phase's output from Firestore.

## Requirements

- Node.js 24 and Python 3.11 (the pinned scipy does not support newer Pythons)
- A [YouTube Data API v3 key](https://console.cloud.google.com/apis/credentials)
- A [Firebase project](https://console.firebase.google.com/) with Firestore and Storage, and a service account
- A [Gemini API key](https://aistudio.google.com/app/apikey)

## Setup

```bash
git clone https://github.com/praneeth-goparaju/youtube-intelligence.git
cd youtube-intelligence

python3.11 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
(cd scraper && npm ci) && (cd functions && npm ci)

cp .env.example .env                                # API keys and Firebase service account
cp config/channels.json.example config/channels.json  # channels to scrape
```

`config/channels.json` lists each channel's `url`, `category` and `priority` (1 to 3). Its `settings` block controls `maxVideosPerChannel`, `includeShorts`, `includePrivate` and `skipShortThumbnails`.

Use a channel's `@handle` or `/channel/` address. An old `/c/` address works only when the channel has the same name as its handle, because the API cannot look those up.

The API does not say which videos are Shorts. The scraper asks for the channel's Shorts playlist, which YouTube keeps but does not document. Where that playlist is missing, only Shorts with a `#shorts` tag or a link to themselves are recognised, and the others are stored as normal videos.

## Running the pipeline

These commands use real YouTube quota (10,000 units a day), Gemini credits and your Firestore. The scraper saves progress and resumes the next day when quota runs out.

```bash
cd scraper && npm start                  # Phase 1; add --update for new videos only, --refresh for fresh stats
cd ../analyzer && python -m src.main     # Phase 2; --mode batch halves the Gemini cost
cd ../insights && python -m src.main     # Phase 3; --dry-run skips Firestore writes
cd ../functions && npm run recommend -- --topic "Hyderabadi Biryani" --type recipe   # Phase 4
```

The analyzer leaves a video out after Gemini gave no usable answer for it three times; `--retry-failed` includes it again. It ends with exit code 1 when a batch failed or no video could be analyzed.

The analyzer, insights and recommender list their options with `--help` (`npm run recommend -- --help` for the recommender). The scraper takes `--update`, `--refresh` and `--ignore-quota`.

## Deploying the API

The recommender runs as Firebase Functions (`recommend`, `ideas`, `generationsSave`, `generationsList`, `health`, and the callables `getRecommendation` and `getIdeas`).

```bash
firebase functions:secrets:set GOOGLE_API_KEY      # Gemini key
firebase functions:secrets:set RECOMMEND_API_KEY   # key clients send as "Authorization: Bearer <key>"
echo 'ALLOWED_ORIGINS=https://your-app.example' > functions/.env
echo 'ALLOWED_UIDS=<Firebase user ID>' >> functions/.env   # accounts that may use the callables, comma-separated
cd functions && npm run deploy
```

Requests without the bearer key are rejected, each key is limited to 100 requests an hour, the callables work only for the accounts in `ALLOWED_UIDS`, `firestore.rules` lets only signed-in clients read channels, videos, analyses and insights, and `storage.rules` makes thumbnails public and read-only. For the local emulator (`npm run serve`), put both secrets in `functions/.secret.local`.

When Gemini fails or does not answer in time, the API answers from built-in templates and sets `metadata.fallbackUsed`. When only a part of an answer is unusable, `metadata.templateSections` names the parts that come from the templates.

## Testing

```bash
pip install ruff==0.17.0
python scripts/verify.py
```

This runs everything CI runs: both Python test suites, the scraper and functions tests, type checks, Ruff lint and format checks, and a contract check between the Python insights output and the TypeScript recommender. Tests block all network access, so they never touch YouTube, Gemini or Firestore.

## Contributing and security

See [CONTRIBUTING.md](CONTRIBUTING.md), [SECURITY.md](SECURITY.md) and the [Code of Conduct](CODE_OF_CONDUCT.md).

## License

[MIT](LICENSE)
