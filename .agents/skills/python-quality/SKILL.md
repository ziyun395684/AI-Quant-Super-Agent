---
name: python-quality
description: 当需要修改Python代码、类型、依赖、格式或进行提交前质量检查时使用。不要在只讨论产品需求或修改非Python文件时加载。
---

# Python quality workflow

## Purpose
Use the project's existing Python environment and quality tools consistently. This is a project-local workflow wrapper around established tools, not a replacement for Ruff, mypy, pytest, or the lockfile.

## Steps
1. Read `pyproject.toml`, lock files, `.python-version`, `AGENTS.md`, and current CI/test commands before changing dependencies.
2. Prefer the existing approved `p311` environment for current Windows PoC work. Do not mutate shared packages unless explicitly approved. For new isolated dependencies, use the project's chosen local environment and update its lockfile.
3. Run the narrowest relevant checks first, then the project-wide checks: `ruff check`, `ruff format --check` (if configured), `mypy` (only configured targets), and `pytest`.
4. Fix root causes; do not silence diagnostics with broad ignores, `Any`, disabled rules, or weakened configuration merely to obtain a green run.
5. Record exact command, exit code, environment/interpreter, package versions, and test result in the relevant report.
6. Review dependency changes for source, version pinning, license metadata, and reproducibility. Never run untrusted install scripts.

## Acceptance
- No new lint/type errors in changed code.
- Existing checks remain green, or pre-existing failures are explicitly identified.
- Dependency and lock changes are reproducible.
- No secrets or local environment files enter Git.

## Safety
Do not print environment variables, credentials, `.secrets`, or real `.env` contents. Do not upgrade or uninstall shared `p311` packages without approval.
