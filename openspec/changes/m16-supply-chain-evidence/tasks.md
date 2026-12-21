## 1. G-A 候选供应链证据

- [x] 1.1 M16-01 / B02 / AT12：对当前固定 Linux amd64 Redis 和 MySQL 生成 SPDX，核对本地镜像 ID；对 Python 及前端锁生成 CycloneDX 并对账全部版本集合。命令、版本、许可字段覆盖与证据路径见 `docs/poc-reports/M16-SUPPLY-CHAIN-REPORT.md`。
- [x] 1.2 B02：58 个公开锁定依赖的版本化 OSV 查询完成，响应无匹配项。许可来源及缺口见同一报告。此项不覆盖镜像漏洞、镜像第三方许可及发行义务。
- [x] 1.3a B02 / AT12：Grype 0.122.1 及有效 `v6.1.10` 本地库，对原固定 SBOM 按 Alpine 3.22 和 Oracle Linux 9 重扫，两个命令均退出 0；Redis 1 条、MySQL 119 条匹配，详见报告。
- [x] 1.3b B02 / AT12：Redis 同版固定 Alpine 修补候选已构建、离线直扫和脱网回归。相同编目下 37→5，Critical/High 从 22→0。证据见报告；未修改 Compose 或运行实例。
- [x] 1.3c B02 / AT12：MySQL 无 Shell 固定候选实际构建及四个所需二进制版本检查通过。直扫 53→28，去除 2 条 Critical，无新增匹配。
- [x] 1.3d-a B02 / AT12：无 Shell MySQL 候选脱网启动、健康、逻辑备份/恢复和停止通过，见 `mysql-no-shell-smoke-final.log`。首轮失败及 2 GiB 门槛均已登记，不替代最终发布验收。
- [x] 1.3d-b B02 / AT12：Oracle 普通 BaseOS OpenSSL/zstd 包按 SHA-256 固定构建候选，直扫 28→24，0 Critical、5 High、19 Medium，无新增公告。候选运行补验和剩余 FIPS/组件适用性仍开放。
- [ ] 1.3e B02 / AT12：候选生产适用性、剩余 5 High、许可证和正式发布物 PARTIAL。责任 M16+M01；核验 FIPS/普通通道、其余发行包修补及最终候选回归后补验，截止 M17-V。

- [x] 1.4 V3.3 T06 / B11：本地非浅历史扫描按完整提交 ID、路径、规则精确许可已核实历史夹具与 B03 已轮换凭证；取消当前树路径豁免、检查全部匹配，新增真实临时 Git 仓库负例及浅历史拒绝。证据见 [T06 收据](../../../artifacts/v33/T06/T06-20261221/result.json)。仅本地凭证模式扫描范围，正式供应链与部署验收不变。

## 2. 正式补验（截止 M17-V）

- [ ] 2.1 B02 / AT12：PARTIAL。责任 M16+M01/M12；正式交付产物生成后重新按实际镜像、服务、工具及前端构建核对组件和漏洞，确认镜像第三方许可、Redis 7.4 的许可适用性与所有发现处置。正式部署继续受阻。
