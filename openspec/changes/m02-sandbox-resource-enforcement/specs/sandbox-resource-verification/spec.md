## ADDED Requirements

### Requirement: 资源限制必须由运行证据验证

沙箱资源验收探针 SHALL 逐项在检查过的隔离容器内执行固定受限程序，不接收自定义代码、镜像、宿主挂载或网络参数。配置检查、缺失证据或意外退出 SHALL NOT 计为通过。

#### Scenario: CPU 与 PID 控制生效

- **WHEN** 固定探针耗尽小额 CPU 配额或尝试创建一个超出 PID 配额的子进程
- **THEN** 对应 cgroup 内核计数 SHALL 增加，PID 检查 SHALL 同时观察到进程创建失败

#### Scenario: 内存超额工作负载终止

- **WHEN** 固定探针在无 swap 的容器内超出内存限额
- **THEN** 控制器 SHALL 确认启动标记、Docker OOM 原因及退出码 137

### Requirement: 墙钟超时由宿主执行

宿主控制器 SHALL 独立计时并在超时后终止本次仍在运行的探针容器，记录执行终止的耗时与实际退出状态。

#### Scenario: 未完成任务超时

- **WHEN** 已开始执行的固定探针超过宿主时限且仍在运行
- **THEN** 控制器 SHALL 对这一个容器发出终止命令并确认容器已退出且非 OOM

#### Scenario: 正常对照提前完成

- **WHEN** 固定对照在时限内正常完成
- **THEN** 控制器 SHALL 记录正常退出且不会发出终止命令
