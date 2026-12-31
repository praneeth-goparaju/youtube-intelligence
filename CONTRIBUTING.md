# Contributing

Thanks for helping. Bug reports and feature ideas are welcome as [issues](https://github.com/praneeth-goparaju/youtube-intelligence/issues); changes are welcome as pull requests to `main`.

## Making a change

1. Set up the project as described in the [README](README.md#setup).
2. Branch from `main` (`fix/...`, `feat/...`, `docs/...`).
3. Make the change with tests. Tests must not call real services: mock the HTTP transport or the Firestore client. The test run fails on any real network connection.
4. Run `python scripts/verify.py` and get it passing. It runs the same checks as CI, and it stops early if you are not on Python 3.11 or have a different Ruff version than CI pins. Run `git config core.hooksPath .githooks` once in your clone, and git runs it before every push.
5. Open a pull request and fill in the template.

Commit messages follow [Conventional Commits](https://www.conventionalcommits.org/), with the phase as scope where it fits, for example `fix(analyzer): retry empty Gemini responses`.

## What the checks enforce

Formatting, lint and types are enforced by Ruff and `tsc`, so there is no separate style guide. CI also checks a few project rules, and the error message says what to change:

- Gemini response schemas must stay under the size limit Gemini accepts and use plain field types.
- Every text field in a Gemini schema must be listed in `shared/allowed_values.py`, with its allowed values or as free text. The lists are rendered into the prompts that are sent to Gemini.
- Every Firestore collection the code uses needs a rule in `firestore.rules`.
- Commands, scripts and links in the docs must exist.
- GitHub Actions are pinned to a full commit, with the version in a comment.

A second workflow looks for packages with known vulnerabilities and for secrets in every commit, also once a week. An example key that it reports goes into `.gitleaksignore` with its fingerprint.

## Things to know

- Running the scraper, the analyzer or a deploy uses real YouTube quota, Gemini credits or Firestore writes. Use the tests and `--dry-run` while developing.
- Dependencies are updated by hand in reviewed pull requests; there is no Dependabot.
- Never commit `.env`, service account files or API keys.
