# CLAUDE.md

YouTube channel analytics in four phases that hand off through Firestore:
`scraper/` (TypeScript, YouTube Data API) → `analyzer/` (Python, Gemini vision + text) →
`insights/` (Python, per-content-type profiles and gaps) → `functions/` (TypeScript recommender, CLI + Firebase Functions).
`shared/` holds the Python config, constants and Gemini settings both Python phases use.

## Checks

Run `python scripts/verify.py` from the repo root inside `.venv` (Python 3.11) before you push.
It runs everything CI runs: pytest, ruff, tsc, vitest, jest and the insights→recommender contract.
Each CLI documents itself with `--help`.

## Things the checks cannot catch

- Never run anything that spends YouTube quota, Gemini credits or writes production Firestore
  (scraper runs, analyzer runs, batch submits, deploys) unless asked. Test with mocked transports;
  tests fail on any real network connection. `insights --dry-run` skips writes but still reads Firestore.
- New Gemini fields: semantic judgments go in `analyzer/src/batch_api/schemas.py` with their allowed
  values listed in the matching prompt in `analyzer/src/prompts/`; anything computable by regex or
  Unicode goes in `analyzer/src/analyzers/local_text_features.py` instead, because the response
  schema has a hard size budget (a test enforces it) and the thumbnail schema has little room left.
- Firestore may still hold legacy analysis types (`title`, `description`, `tags`, `content_structure`);
  keep the insights fallback to legacy `title` when `title_description` is missing.
- Keep `firestore.rules` as the list of collections: a new collection needs its own rule (a test checks).

## Model routing

- **opus**: Gemini prompt and schema work, batch-pipeline debugging, statistics in `insights/`.
- **sonnet**: scraper features, CI fixes, tests, docs, dependency maintenance.
