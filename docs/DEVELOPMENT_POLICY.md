# Development Policy

## Product boundary
- V1 focuses on autonomous quantitative research, historical backtesting, independent audit, and historical replay.
- Real-money trading, broker live-order gateways, live credentials, and production order routes are prohibited.
- Real market data and paid model/API access require user-side authorization and local configuration.
- Synthetic data must be labelled as synthetic in code, reports, UI, and acceptance evidence.

## Engineering workflow
- Follow `MASTER_TODO.md`, `ACCEPTANCE_CRITERIA.md`, OpenSpec and project Skills.
- Use G-A for module-level capability, G-B for cross-module integration, and G-C for final V1 acceptance.
- A module's unfinished downstream integration must not block independent development.
- Do not lower acceptance criteria to make a gate pass.
- Record PASS, PARTIAL, FAIL, BLOCKED, and NOT_RUN accurately.
- Run relevant tests after each coherent batch; do not claim unrun tests passed.

## Git workflow
- `main`: stable baseline.
- `develop`: integration branch.
- `feature/*`: isolated development branches.
- No force pushes.
- Never commit secrets, credentials, local DBs, or private data.
