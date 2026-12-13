## 1. G-A 离线模块

- [x] 1.1 实现固定适配器、授权策略、等级路由、超时分类、结构化合成结果和有界缓存；专项覆盖边界与回退。
- [x] 1.2 实现默认零预算、合成预留端口、费用未知保留与已知结算；验证调用顺序、重复认领及失败关闭。p311 / pytest 8.3.3：20 个单元通过，见 `artifacts/m03-offline-model-gateway/targeted.xml` 及与 M04 共跑的 `artifacts/m04-task-state-machine/affected.xml`。

## 2. 未完成验收（截止 M17-V）

- [x] 2.1a POC-09 阶段一：无网络固定子进程 Mock 的成功计量、发出前取消、超时和发出后取消通过。见 `artifacts/m03-process-fixture/affected.xml` 及 `docs/poc-reports/M03-PROCESS-FIXTURE-REPORT.md`。
- [x] 2.1b POC-09 阶段一、M03-02：固定 LiteLLM 1.113.3 候选及 61 项 SHA-256 锁；OSV 查询 0 匹配；核查无 `.pth` 启动钩子并以 PRODUCTION 模式规避 DEV dotenv 加载；隔离本地 Mock 同用例对照成功，HTTP 500 单请求且零重试。未选为生产依赖；进程级 loopback guard 不是安全沙箱，真实授权/预算/审计接线仍未验。报告：`docs/poc-reports/M03-PROCESS-FIXTURE-REPORT.md`；锁：`poc/model_gateway/candidate/litellm-requirements.lock`；原型：`scripts/m03_litellm_candidate_probe.py`；日志：`artifacts/m03-litellm-candidate/`。
- [ ] 2.2 AT09 BUD-05/06/07、POC-20、POC-09 阶段二：BLOCKED/NOT_RUN；证据 `docs/poc-reports/M02-ACCEPTANCE-DIAGNOSIS.md`。责任 M02+M03：持久的独占调用认领、四级预算/熔断、撤销/支付授权及秘密控制就绪（B05/B07），经批准后补真实调用、明确未发送取消、崩溃保留、Token/真实账单对账和成本归因；当前真实预算为零。
- [ ] 2.3 AT01/09/12，POC-09 数据外发与凭证保护：NOT_RUN；责任 M03/M04/M06，服务端身份、数据级别、出站授权、审计和真实任务接线就绪后联验。固定用例禁止外发不替代部署隔离与真实授权验收。
