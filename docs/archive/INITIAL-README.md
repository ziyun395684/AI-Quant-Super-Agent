# AI Quant Super Agent

AI Quant Super Agent is a research and development platform for short-term strategy research on China A-shares and domestic futures.

## Project principles

- Research, backtesting, evaluation, independent audit and historical replay are the V1 focus.
- Real-money trading and live broker order routes are prohibited.
- Synthetic data is used for development until authorized market-data sources are configured locally.
- Strategy results must be reproducible and must distinguish synthetic validation from real-market validation.
- Safety controls and independent audit boundaries must not be bypassed.

## Repository status

This repository has been verified as empty before initialization. This first commit establishes repository governance only. Existing project source from the supplied AQS engineering snapshot is being staged for a separate, reviewed source-import commit; this README does not claim that the full application has already been migrated.

## Planned top-level structure

- `docs/`: product, architecture, decisions and engineering documentation
- `prototypes/`: approved HTML/UI prototypes
- `aqs-poc/`: current Python PoC and incremental implementation
- `openspec/`: change proposals and specifications
- `.agents/skills/`: project-specific Codex skills

## Development workflow

1. Preserve existing implementation and evidence.
2. Work in feature branches for material changes.
3. Run relevant tests and record exact results.
4. Keep synthetic-data evidence separate from authorized real-data evidence.
5. Do not commit credentials, secrets, local environment files, database volumes or generated private datasets.

See `docs/REPOSITORY_BOOTSTRAP.md` for the source migration plan.
