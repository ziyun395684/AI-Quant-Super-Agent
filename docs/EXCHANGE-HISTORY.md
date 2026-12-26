# 期货公开日报与本机复核

适用于 T37 的本机历史研究。命令在项目根目录运行，Python 3.11 标准库即可访问日报，沿用项目 p311。默认只读已经取得的官方报表，写入位置限定在本项目的 `artifacts/exchange-history/`。原始数据、账户和个人目录不进 Git。只允许公开 HTTPS 读取，禁用跳转，按顺序请求，不传账号、密钥、持仓或本机行情。上期所允许遵守声明的非商业浏览与下载。多人服务、转发或商业使用须另核许可。[上期所声明](https://www.shfe.com.cn/disclaimer/)

## 使用

```powershell
$python = 'C:/Users/hbq/.conda/envs/p311/python.exe'
& $python -I -B scripts/exchange_sync.py sync --venue SHFE --from 2026-10-30 --through 2026-11-30 --online
& $python -I -B scripts/exchange_sync.py sync --venue CZCE --venue INE --from 2026-11-10 --online
& $python -I -B scripts/exchange_sync.py reconcile --online
& $python -I -B scripts/exchange_sync.py reconcile
& $python -I -B scripts/exchange_sync.py sync --venue SHFE --from 2026-10-09 --through 2026-12-02 --online
& $python -I -B scripts/exchange_sync.py reconcile --two-windows --online
& $python -I -B scripts/exchange_sync.py reconcile --two-windows
```

- `sync` 支持多个场所和按日期区间补缺。使用 `--latest` 代替 `--through` 时，按上海时间 18 点及最近工作日确定截止候选日期。每次启动时重验本地快照，只请求缺失的日期。未安装系统常驻进程或计划任务。每批最多跨 366 个自然日。工作日仅是查询候选，节假日无报表会标为未证实，不能据此推断应有交易。
- `--refresh --online` 核对上游更正。每份原件按 SHA-256 寻址，发布日期和本机取得时间分开。一个交易日的全部来源验证和离线重放均通过才替换当前索引。旧清单保留，研究任务持有原快照号。失败保留上次指针并非零退出。不自动用前一天补值。手工更换解析版本后可用 `--reindex` 离线重新核对原件。
- `sync` 输出逐日结果，`OBSERVED` 仅表示收到合格日报。缺价单列，不做价格插补。选中范围任一来源失败返回 2，其他独立日期和场所仍处理。无参数指定场所时包含全部六个入口。中金所、大商所、广期所当前未建立可靠的 HTTPS 日报样本，会明确报未核实。不得关闭 TLS 校验或拿第三方数据填充。
- `reconcile` 独立复算已核准的合约范围。使用 [通达信既有目录](DATA-SOURCES.md)，对照原始数据摘要、真实上市和到期日期、六项行情及结算、前结算连续性、官方交易日序号、发布时间、夜盘所归交易日和当期规则。成交量与持仓量按交易所逐条核对整数顺序，一致后仅在核准交集内使用官方数值。原 v1 导入器的两个字段名不构成数量顺序的证据，未改写原始文件或历史导出。
- 历史账本写到 `verified/<摘要>.json`，包含逐日权益、保证金、费用、前一日决策和每笔模拟成交。校验失败不生成通过结论，不调用模型、不启动盲测。

## 本机范围

扩展命令 `--two-windows` 同时复核[节后夜盘恢复公告](https://www.shfe.com.cn/publicnotice/notice/202609/t20260921_833503.html)。2026 年 10 月 9 日为前结算锚，10 月 12 日至 12 月 2 日分成两段各 19 个交易日，合约不变。月度样本完全落在扩展范围内，不重复计数。T37 固定账本只供检查数据和会计。两轮独立研究须使用各自的训练区间、策略、协议和账本，并记录这段历史已被用于工程复算。

上期所螺纹钢 RB2701、RB2705，2026 年 10 月 30 日为前结算锚，11 月的 21 个交易日为复算区间。规则按[当期品种细则](https://www.shfe.com.cn/regulation/exchangerules/productrules/202512/t20251231_829962.html)、[交易时间](https://www.shfe.com.cn/services/calenderandholidays/tradinghours/)、[日交易快讯与结算参数](https://www.shfe.com.cn/reports/tradedata/dailyandweeklydata/)和[当日业务参数](https://www.shfe.com.cn/reports/businessdata/prmsummary/)交叉核实。五份逐日文件按报告日期和发布时间绑定。逐日交易参数与当晚结算参数分开，次日盘中比例核对前日结算比例。按报告披露的普通费率逐腿计费，平今折扣单列，不模拟日内开平。临近交割、节假日特殊场次、单边停板与资料不一致均不纳入该范围。

账本使用人民币 10 万元初始现金、一次一手、当日数据全部发布后才决策、次交易日收盘模拟成交，每腿另扣一跳作为滑点假设。先持近月多单，第六个交易日收盘后决定换远月，第十一个交易日收盘后反向，第十六个交易日收盘后退出。两条计算路径分别以分和元记账，逐笔核对。只模拟交易所最低资金要求和交易所手续费，不含经纪商加收、真实排队或逐笔市场冲击。不能据此判定执行优势、收益增量或独立研究资格。

郑商所和上海国际能源交易中心仅纳入行情层。新增合约或月份先核准当期规则和时段、限仓、保证金、费率、流动性及连续的真实到期链，再进入受限账本。无自动晋级。
