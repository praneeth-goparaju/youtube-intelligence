# Security Policy

## Reporting a vulnerability

Please do not open a public issue. Report it through [GitHub private vulnerability reporting](https://github.com/praneeth-goparaju/youtube-intelligence/security/advisories/new) with a description, steps to reproduce and the likely impact. You should get a reply within a few days.

## Scope

The code in this repository: the Firebase Functions API, the scraper, analyzer and insights phases, and the Firestore and Storage rules.

## Running it safely

- Keep keys in `.env` (ignored by git) and in Firebase secrets, never in code. Rotate any key you think was exposed.
- Set the `RECOMMEND_API_KEY` secret before deploying; the API rejects every request without it.
- Set `ALLOWED_ORIGINS` in `functions/.env` to the sites that may call the API.
- Set `ALLOWED_UIDS` in `functions/.env` to the Firebase accounts that may use the callables. Without it they refuse everybody.
- Deploy `firestore.rules` and `storage.rules` with the functions. Clients can never write; Firestore reads need a signed-in user, and thumbnails in Storage are public.
