# 本地仓库整合与分支布局（2026-12-14）

历史原因是同一工程在两套并行历史里各自推进：`master`（本地 B2 基线，从未推送）与 GitHub 上的 `develop`/`main`/`source-import` 无共同祖先，另有 `.codex` 下两个工作树各自检出不同分支。本次把全部内容收敛到一个本地仓库，GitHub 远端仅作为已取回的旧副本。

## 当前结构

| 分支 | 用途 | 说明 |
| --- | --- | --- |
| `develop` | **唯一开发线** | 原 GitHub `develop` 5e4bf13 之上追加 eabd809（证据链接与模块规格恢复）。当前检出分支。 |
| `archive/local-master` | 只读历史 | 原本地 `master` 线 + 895c33b 检查点（B2.2 skills、M02 OpenSpec、探测脚本与测试）。 |
| `archive/source-import` | 只读历史 | 原 `source-import` 2416304，与 GitHub 侧同名分支完全一致。 |
| `archive/github-main` | 只读历史 | 原 GitHub `main` 指针 d683edd。其文件树与 `develop@5e4bf13` 逐字节相同，只保留 3 个提交的短历史。 |

- 不再对 `archive/*` 提交；需要旧内容时用 `git show archive/<name>:<path>` 或 `git checkout` 到临时工作树。
- `develop` 已解除对 `origin/develop` 的上游跟踪，避免远端删除后出现失效上游提示。
- 整合前完整历史备份：`../aqs-git-archive-20261214.bundle`（`git bundle verify` 通过，含全部本地与远端 refs）。确认无用后可删除。

## 内容核对结论（删除 GitHub 前）

- GitHub 侧只有三样负载：3 个分支的提交、1 个已合并 PR #1（`source-import` → `develop`，合并提交 c17c813 已在 `develop` 历史中）、CI 运行记录。无 issue、无 release、无 tag、无 wiki。
- `main` 的文件树与 `develop` 完全相同；`source-import` 的全部文件也存在于 `develop`，差异仅为旧版本内容。
- 原工作树的 93 个未提交路径全部已在 `develop` 中存在；其中 7 个（AGENTS.md、BLOCKERS.md、DEVELOPMENT_PROGRESS.md、MASTER_TODO.md、SOURCE-IMPORT-REPORT.md、M02 tasks、`tests/unit/test_m02_simulated_order_authority.py`）以 `develop` 版本更新，未用旧副本覆盖。`SOURCE-IMPORT-REPORT.md` 现已归档至 `docs/archive/SOURCE-IMPORT-REPORT.md`。
- 仅 `archive/local-master` 才有的内容：`docs/poc-reports/S1-01-evidence/` 中 15 个被引用的证据文件已补入 `develop`（eabd809），其余未引用证据随 `archive/local-master` 保留。
- `git fsck` 无不可达提交；`.gitignore` 的凭证排除规则（`/.env`、`/.secrets/`、`*.pem`、`*.key`、`*.p12`、`*.pfx`）保持有效。

## GitHub 仓库已删除（2026-12-14）

`ziyun395684/AI-Quant-Super-Agent` 已由仓库所有者删除，`gh api` 返回 404；本地已执行 `git remote remove origin`，当前无任何远端。全部内容保留在 `develop`、`archive/*` 与 `../aqs-git-archive-20261214.bundle`。

```powershell
git remote add origin <新地址>  # 需要重新托管时执行，默认只推 develop
```

CI 配置（`.github/workflows/`）随分支保留在本地，删除 GitHub 仓库不影响文件本身，只影响远端运行记录。
