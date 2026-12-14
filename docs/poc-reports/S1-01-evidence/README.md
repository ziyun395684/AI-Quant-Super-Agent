# S1-01 本地交付证据索引

本目录包含 `S1-01-MYSQL-REPORT.md` 当前引用的15个证据文件。文件从用户原 `master` 工作区的 `docs/poc-reports/S1-01-evidence/` 逐个复制至此；原工作区未修改。复制时逐文件比对 SHA-256，结果一致。常见凭证模式扫描未命中，但这不是全面秘密扫描或许可审查结论。

本目录中的记录是历史 PoC 证据，不代表本次重新执行，也不把 PoC 结果提升为系统或发布验收。远端 `develop` 尚未收到本地改动；提交前仍须进行人工复核。

| 文件 | 字节 | SHA-256 |
|---|---:|---|
| `20261212-runtime-blocker.md` | 3866 | `13c4a49ae8570227a32477c21a13125a7cbf028e694aec5b477d17e081adeb94` |
| `db-01-14-junit-final.xml` | 1815 | `976a86e6976fd3bf12cfa2375bc85db84458990d208437da5d34234c4a91d7de` |
| `db-01-14-pytest-final.log` | 247 | `bd05de29a897aea6dfa9c64689e4a70b3e22bd8663fbc0fd8af1aee835ec24f7` |
| `mysql-image-metadata.json` | 634 | `59d634f767804685078d2a4c32d9f1f208804fc1b24013df3d8024a27ed17fe1` |
| `tcp-proxy-compose-config-check.txt` | 171 | `b52c3b509ff11f7d9f30dad0ffc1c3e7f83ea79f305bea120f50488b5d860636` |
| `tcp-proxy-compose-effective-check.txt` | 553 | `3d7fe4f69bf7b5d9adc947679ee04fcab2c627e8ffc29a9686296a66e4fad38b` |
| `tcp-proxy-compose-effective-summary.json` | 890 | `a08c78febd6e47d0f7c9bc70c448f6cb14c23080d548217a7c3c3525339c86f3` |
| `tcp-proxy-egress-gate.txt` | 1395 | `56ec79efe26fa7b3bcea9a43b190c28b048ba13141f5f3aa162fd0b08dc44a4c` |
| `tcp-proxy-image-preflight.txt` | 1267 | `f34ea0592dd4876f31d27407f8be2e29f67baf0c2881bcf0bedafd25cc1b4289` |
| `tcp-proxy-license-check.txt` | 348 | `5e2830a412eeb919c1d409f03894968997db20fa446ba5e60c87c07cb7d478f6` |
| `tcp-proxy-manifest-34.json` | 1004 | `bcadc4a5bcfe470182d57410aa8d30a814afd4fac8708d269d507e5e6a981e5a` |
| `tcp-proxy-official-dockerfile-check.txt` | 302 | `5a2817b828c2c6d582930bf7518025b247219841cd8e06256d5aefceb2ebf830` |
| `tcp-proxy.compose.candidate.yaml` | 927 | `b0ec80eccba8e46972a6c35ab9d14eb63da6cb5a333cfaeffd355b3db295a6d5` |
| `tcp-proxy.haproxy.cfg` | 287 | `584d82f4f7e5009f93203ed231f504f8f4d147ac8bea5c02733874ea329350aa` |
| `unit-tests.junit.xml` | 336 | `0821392989758a6ade6864571a7be7a414e7695556833614b040399897f1b073` |

来源快照标识：原工作区分支 `master`，HEAD `5ceec2395a47729eb3b90f65a4ab8ae0df960cc9`；记录于 2026-12-13。
