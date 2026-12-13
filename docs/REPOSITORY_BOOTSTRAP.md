# Repository Bootstrap and Source Migration

## Repository
- GitHub: https://github.com/ziyun395684/AI-Quant-Super-Agent
- Default branch: main
- Integration branch: develop
- Source baseline: user-provided `aqs-poc-source.zip` plus subsequent M05/M06/M07/M08 incremental work recorded in the active development workspace.

## Safety rules
- Never commit credentials, `.secrets/`, real `.env`, database dumps, local databases, private market data, virtual environments, caches, or tool binaries.
- Keep the prohibition on real-money trading and live broker order routes.
- Preserve existing code and tests; do not claim an import is complete until the imported tree is checked against the source manifest.
- Distinguish source-imported code from changes authored after import.
- Do not force-push or rewrite main history.

## Migration sequence
1. Initialize repository governance and `.gitignore`.
2. Import the sanitized project source into a dedicated `source-import` branch.
3. Include the current B2.2 project controls, OpenSpec changes/specs, skills, tests, POC modules, infrastructure templates, and reports.
4. Exclude local runtime artifacts, secrets, generated databases, caches, virtual environments, and large private evidence.
5. Run a source manifest check and tests in a compatible Python 3.11 environment where available.
6. Merge the reviewed source-import branch into `develop`; keep `main` as the stable baseline.
7. Continue feature development on branches and integrate through reviewed commits.

## Current status
Repository governance is initialized. Full source import is NOT YET COMPLETE. The supplied source snapshot and subsequent isolated workspace contain code and test evidence, but their complete tree has not yet been committed to GitHub.
