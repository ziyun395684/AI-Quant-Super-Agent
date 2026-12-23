## ADDED Requirements

### Requirement: LAB 产物交接绑定任务和角色
LAB 的冻结、策略与回测阶段 SHALL 校验当前任务对应的成功上游、上游路由角色及实际产物摘要；新草案保留机会扫描与选择的调用引用。未开通的研究级阶段不得通过该路径执行或授予资格。

#### Scenario: 相同摘要的其他任务不是合法上游
- **WHEN** 冻结请求改用另一个成功任务的相同草案，或上游派发角色与对应 WorkType 不符
- **THEN** 不冻结协议、不派发策略，研究进入明确失败终态

### Requirement: LAB 立项可按宿主价值权重排序
显式启用价值权重时，LAB SHALL 在已授权且通过质量筛选的训练候选中进行确定性排序，记录各维度贡献所据的输入与 TOP-3 顺序；不授予模型配置或绕过硬性门槛的权限。

#### Scenario: 新颖性权重改变实际派发
- **WHEN** 独立离线运行使用同样数据，其中一个标的有可见的既往实验，只改变受信任宿主的价值权重
- **THEN** 合法候选顺序及选择可改变；不能利用未来、私有或未核验记忆，重建原 Mission 不能更换权重

### Requirement: LAB 立项使用有界证据意见
完整离线研究 SHALL 将一轮确定性训练样本可用性复核及立项决定写入同一受控事务；普通讨论不得授权执行或授予资格。

#### Scenario: 平坦样本不创建方向假设任务
- **WHEN** 可追溯的训练收盘全部相同，无法在该样本观察固定方向信号
- **THEN** 持久化有界反对意见与 NO_OP，不创建假设任务

#### Scenario: 发布失败不留下已结案讨论
- **WHEN** 有训练价格变化但写入受控下游任务失败
- **THEN** 回滚同一事务内的讨论、发件箱和任务写入

### Requirement: 拒绝过期及错误任务租约
任务状态机 SHALL 仅接受与当前任务、Worker、租约代次及修订匹配的未过期 Worker 更新。

#### Scenario: 过期后重新领取
- **WHEN** 旧租约到期并发生退避和重新领取
- **THEN** 旧租约不能提交，合法旧检查点保留，新租约可继续执行

### Requirement: 暂停和有限恢复
任务状态机 SHALL 保留暂停前已提交的检查点及退避，恢复不直接完成任务；取消和终态不得重新领取。

#### Scenario: 达到尝试上限
- **WHEN** 当前尝试失败或到期且重试已耗尽
- **THEN** 状态变为失败终态，不再发新租约

### Requirement: 合成快照与事件事务一致
合成任务日志 SHALL 在同一事务中按旧修订更新快照并追加不含凭证的 Outbox 事件。

#### Scenario: 并发写入或 Outbox 失败
- **WHEN** 两个写入者使用同一修订号，或者状态写入后 Outbox 失败
- **THEN** 最多一个并发事务提交；事件失败时快照和事件均不提交

### Requirement: 有界研究讨论
多 Agent 研究讨论 SHALL 声明议题、目标、结束条件和参与身份集合，单次讨论不超过五轮；每轮无新增证据或重复既有结论时 SHALL 停止继续调用模型并交回总指挥重新评估。讨论结论仅为研究决策，SHALL NOT 视为科学验收；独立审计意见 SHALL 原样保留为分歧。

#### Scenario: 轮次耗尽
- **WHEN** 讨论达到声明的最大轮次后仍无结论
- **THEN** 会话进入阻断状态，后续发言被拒绝并要求总指挥重新评估

#### Scenario: 无新证据或重复结论
- **WHEN** 某一轮没有引入此前未出现过的证据，或该轮发言只是重复既有结论
- **THEN** 会话立即阻断，不再产生新的模型调用

#### Scenario: 结论生成结构化任务
- **WHEN** 总指挥确认结论并指定任务类别
- **THEN** 生成的结构化任务按十身份路由规则指派唯一责任 Agent，分歧以发言标识保留，并追加有序事件；若配置了合成任务日志，该任务以对应七级优先级和讨论幂等键登记为就绪任务，不授予运行许可

### Requirement: 七级优先级与幂等创建
任务 SHALL 携带七级调度优先级（安全、实时监控、人工指令、独立审计、进行中研发、新机会、后台优化），优先级只影响领取顺序，SHALL NOT 突破依赖、尝试额度、安全权限或预算约束。领取 SHALL 优先选择最高优先级、其次最早就绪的任务。未完成任务的优先级 SHALL 仅由总指挥调整；专业 Agent 只能申请。同一幂等键的未完成任务 SHALL 复用既有任务而不新建行或事件；前一任务进入终态后才允许新任务复用该键。

#### Scenario: 高优先级不能绕过门槛
- **WHEN** 高优先级任务的依赖未成功或尝试额度已耗尽
- **THEN** 该任务不被领取，优先级不改变拒绝结果

#### Scenario: 重复创建同一工作
- **WHEN** 使用相同幂等键再次创建任务且前一任务未进入终态
- **THEN** 返回既有任务标识，不新增任务行或事件

#### Scenario: 非总指挥调整优先级
- **WHEN** 专业 Agent 尝试直接修改任务优先级
- **THEN** 操作被拒绝，只有总指挥可调整并追加有序审计事件

### Requirement: 运行中任务在安全检查点迁移全局模式
运行中任务 SHALL 仅在写入安全检查点时采纳当前全局运行模式的修订号；模式切换本身 SHALL NOT 立即中断正在执行的步骤。全局安全控制不处于运行状态时，任务检查点 SHALL 立即被拒绝；非法模式修订号 SHALL 被拒绝且不改变任务快照。

#### Scenario: 模式切换后于下一检查点生效
- **WHEN** 全局模式在任务运行期间切换，任务随后提交安全检查点
- **THEN** 该检查点记录新的模式修订号，此前任务快照中的旧修订号保持不变

#### Scenario: 紧急停止立即阻断检查点
- **WHEN** 全局安全控制被紧急停止，未完成任务尝试提交检查点
- **THEN** 检查点被拒绝，任务不写入新检查点

### Requirement: 自动生成研究计划与任务依赖
系统 SHALL 由研究主题确定性生成有序本地研究计划（数据快照→协议→回测→walk-forward→稳健性→报告→复核），每步声明工作类型并仅依赖前一步；写入任务日志时 SHALL 通过不可变依赖边建立前置关系，重复生成同一主题 SHALL 复用既有任务而不重复创建。非法输入 SHALL 被拒绝且不写入任务。

#### Scenario: 主题生成链接任务
- **WHEN** 为研究主题生成本地研究计划
- **THEN** 生成顺序链接的七步任务，首步 READY，后续步骤在父任务成功前保持 WAITING 且不可领取

#### Scenario: 重复生成同一主题
- **WHEN** 同一主题（忽略大小写与多余空白）再次生成计划
- **THEN** 复用既有任务 ID，任务数量不增加

### Requirement: 立项前检索历史研究经验
生成本地研究计划前，系统 SHALL 按研究主题检索已通过独立验证的本地实验记忆并展示给发起者；未验证记忆、非实验类型记忆与不同可见性范围外的记忆 SHALL NOT 出现在结果中；记忆库不存在时 SHALL 返回无历史且不创建文件。历史检索只提供参考，SHALL NOT 自动修改研究计划或授予执行许可。

#### Scenario: 立项前展示相关历史研究
- **WHEN** 本地研究计划创建前以主题检索记忆库
- **THEN** 仅返回内容匹配主题且已验证的本地实验记忆，并在命令行输出中列出

#### Scenario: 无记忆库时不产生副作用
- **WHEN** 未提供记忆库或记忆库文件不存在时生成研究计划
- **THEN** 输出“相关历史研究：无”，且不创建记忆库文件

### Requirement: 本地异常任务隔离与自动重新分配
本地任务日志 SHALL 支持确定性恢复 tick：RUNNING 任务租约到期且累计过期次数未达阈值时 MUST 经既有状态迁移回到 `retry_wait` 或 `failed`；累计租约过期次数达到阈值，或持久分配与当前角色策略不符时，任务 MUST 被暂停隔离并记录原因与审计事件，隔离任务 MUST NOT 被领取或重新分配，直至人工解除隔离并经 `RESUME` 恢复。恢复 tick SHALL 在重试延迟到期后，按不可变持久分配把就绪/重试任务自动重新认领给原策略路由 Agent；重复 tick MUST NOT 重复分配，无持久分配的任务 MUST 保持原状等待普通领取。

#### Scenario: 租约过期重试后自动重新分配
- **WHEN** 已分配任务租约到期但未达过期阈值，恢复 tick 返回任务到 `retry_wait`，重试延迟到期后再次执行恢复 tick
- **THEN** 任务回到 `running` 并由同一策略路由 Agent 持有新租约，尝试次数增加
- **AND** 在同一时刻重复执行恢复 tick 不产生新的分配或事件

#### Scenario: 连续租约过期或分配失效进入隔离
- **WHEN** 任务累计租约过期次数达到阈值，或持久分配与当前角色策略不一致
- **THEN** 任务被置为 `paused` 并记录隔离原因，普通领取与自动重新分配均被拒绝
- **AND** 人工解除隔离并恢复后任务可再次按持久分配被重新认领

### Requirement: 本地合成任务执行器
本地任务执行器 SHALL 在单次 tick 中先处理租约过期，再按任务优先级、就绪时间和任务 ID 顺序至多认领并执行 `max_tasks` 个任务；就绪或重试任务 MUST 通过既有状态机与角色路由认领，已有持久分配的任务 MUST 沿用原工作类型，隔离、暂停或依赖未满足任务 MUST NOT 被领取执行；执行 MUST 是确定性本地合成步骤（不调用模型、工具或外部系统），成功 MUST 写入基于任务 ID 与尝试次数的 SHA-256 结果摘要，合成失败 MUST 按尝试额度进入重试等待或失败终态；恢复模块已重新分配给运行中的未过期任务 SHALL 被接管执行；持久分配与角色策略不符的任务 MUST 被隔离而非执行；重复 tick MUST NOT 重复执行已完成任务。

#### Scenario: 就绪任务被确定性执行成功
- **WHEN** 本地任务日志存在就绪任务且无过期租约
- **THEN** tick 认领该任务并写入成功终态与确定性结果摘要，任务分配绑定为默认工作类型的路由 Agent
- **AND** 再次 tick 不重复执行该任务

#### Scenario: 合成失败与依赖门控
- **WHEN** 合成失败注入命中任务，或子任务依赖尚未成功的父任务
- **THEN** 失败任务按尝试额度进入 `retry_wait` 或 `failed`，依赖子任务保持未执行
- **AND** 隔离或持久分配被篡改的任务被暂停隔离且不执行

### Requirement: 本地后台 Worker 定时循环
本地任务调度 SHALL 提供周期性执行入口，按固定间隔调用既有本地合成 Worker tick（先过期租约扫描、再按优先级执行合成任务），并在每次 tick 后同步终态回执与异常通知。循环 MUST 支持显式时间戳的有界运行（每次 tick 时钟按间隔推进，并可被停止事件中断）与守护线程后台运行；后台线程 MUST 拒绝重复启动、停止时等待线程退出，单次 tick 异常 MUST 被记录且不终止后续 tick。循环 MUST NOT 声称启动真实 Worker 进程或执行模型、工具与市场副作用。

#### Scenario: 有界定时推进重试直至终态
- **WHEN** 存在重试延迟为 5 秒、最大尝试 2 次的失败任务，定时循环以 5 秒间隔运行 3 个 tick
- **THEN** 第一个 tick 任务进入重试等待且不发回执，第二个 tick 任务进入失败终态并各发一条回执与异常通知，第三个 tick 无任务且不重复发帖
- **AND** 每两个相邻 tick 之间的休眠时长为 5 秒

#### Scenario: 后台线程启动、停止与异常隔离
- **WHEN** 定时循环在守护线程中启动，某次 tick 抛出异常，随后执行停止
- **THEN** 循环记录错误计数与最后错误信息并继续后续 tick 完成任务
- **AND** 重复启动被拒绝，停止后不再产生新 tick 且再次停止返回未停止

### Requirement: 本地讨论角色模型发言
本地多 Agent 讨论 SHALL 允许 OPEN 会话中的声明参与角色使用其自己的模型配置生成一条发言。提示词 MUST 包含角色职责、讨论主题、目标、结束条件、当前轮次与最近若干条已有发言；模型输出 MUST 为仅含 `claim` 字段的 JSON 对象，`claim` 长度 3–2000 且不含控制字符或换行。校验通过的 `claim` MUST 通过既有讨论发言存储写入并保留轮次与阻塞规则；模型输出非法、调用失败、角色未配置或停用、会话非 OPEN 或角色不是声明参与者时 MUST 拒绝且不得写入任何发言。

#### Scenario: 参与者各用其角色模型发言
- **GIVEN** 会话包含 A02 与 A06，两角色分别配置不同模型
- **WHEN** 依次为 A02 与 A06 生成发言
- **THEN** 两次模型调用分别使用各自模型与密钥，A06 的提示词包含 A02 已记录的发言，两条发言按角色写入同一轮次

#### Scenario: 非法输出或失败角色被拒绝且不写入
- **WHEN** 模型返回非 JSON、多余字段、空/超长/含换行 `claim`，或角色未配置、停用、调用失败、会话已关闭
- **THEN** 拒绝生成且讨论中不新增任何发言

### Requirement: Offline stock Missions wait for authorized windows
The LAB_OFFLINE worker SHALL persist a Mission approval and its window allocation together. It SHALL accept only bounded synthetic stock MOCK work. An event identifies one immutable window and due time. A tick SHALL dispatch at most one new round, and the scheduler SHALL age waiting research projects within their priority class. Ordinary two-round entry points retain their previous limit.

#### Scenario: Idle and out-of-order notifications
- **WHEN** no new window is due for seven virtual days, or a later version arrives before its predecessor
- **THEN** the worker makes no research tasks or model requests until the missing authorized version is due
- **AND** duplicate deliveries have no extra effect, and ordered deliveries can produce more than two linked rounds without changing the approved scope.

#### Scenario: Stop, expiry or unavailable resources
- **WHEN** a stop, changed authority, exhausted budget, deadline or repeated lack of information prevents further work
- **THEN** the worker records a reason, blocks new work and distinguishes idle or paused Missions from completed, failed or stopped Missions
- **AND** a NO_OP does not count as a successful evaluation.

#### Scenario: Explicit recovery
- **WHEN** another worker takes over a previously active session
- **THEN** it pauses outstanding work, rejects the previous lease generation, and requires explicit authorization to resume
- **AND** it reconciles a completed round against the ordered archives and settled request records before confirming the delivery. An uncertain action is never automatically resubmitted.

#### Scenario: The registry changes across a shared-session restart
- **WHEN** an instance lacks a project registered in the shared journal at claim or release time
- **THEN** the worker SHALL reject the operation before changing the session or project states. The full replacement worker SHALL pause all outstanding projects on takeover and require explicit recovery.

#### Scenario: The last execution attempt completed before acknowledgement
- **WHEN** an authorized operator resumes a paused dispatch with a matching archived result, verified usage, valid controls and the next pending event
- **THEN** confirmation SHALL atomically close that wake-up, advance the Mission and consume the event once without another lease or change in the attempt count
- **AND** a missing or inconsistent result SHALL remain unconfirmed. An exhausted task interrupted before dispatch SHALL never be scheduled for another attempt.

#### Scenario: Explicit recovery interrupted before reclaim
- **WHEN** the session releases or expires after an operator resumes an undispatched wake-up and before the next claim
- **THEN** the replacement SHALL pause the same task again. Each explicit resume SHALL verify the pending task, its journal revision, remaining attempts and the unconsumed event. Only the next claim SHALL spend an attempt.
- **AND** missing or inconsistent dispatch evidence SHALL NOT authorize recovery or make an existing attempt eligible as a new task. Repeated pauses SHALL leave the original execution cap, approval and stop controls in force.
