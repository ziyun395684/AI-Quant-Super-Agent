# PoC V2.0（现行验证方案）
仅 S0 当前获准；候选金额不构成付费授权。执行前核验命令、路径、版本及资源。
# **AI Quant Super Agent**

# **全新工程技术 PoC 验证方案 V2.0**

本次正式采用全新独立工程建设方案（Greenfield Development）。

此前已经开发的 AgentQuant 工作台及相关业务代码，不再作为新系统的工程依赖。取消旧工程迁移、专项备份、历史缺陷修复及兼容性重构任务。

但此前确认的全部产品需求、系统架构、科学验证标准、高保真界面设计和安全约束继续有效。

本次 PoC 的目标是为正式开发建立一套**经过实际验证的技术基础设施、核心技术选型及工程能力基线**，避免 Codex 在后续开发过程中反复更换框架、数据库和系统架构。

# **第一章：文档基本信息**

| 属性         | 内容                         |
| ------------ | ---------------------------- |
| 项目名称     | AI Quant Super Agent         |
| 文档编号     | AQS-POC-002                  |
| 文档名称     | 全新工程技术PoC验证方案      |
| 文档版本     | V2.0                         |
| 编制日期     | 2026年12月12日               |
| 产品基线     | PRD V1.1                     |
| 架构基线     | SAD V1.2                     |
| 界面基线     | V2.0高保真原型及历史回放修订 |
| 工程模式     | 全新独立工程                 |
| 当前产品目标 | V1自主量化研发版             |
| 运行环境     | Windows + WSL2 + Docker      |
| 真实资金交易 | 架构级禁止                   |
| 文档状态     | 待执行、待技术验收           |

## **1.1 本次PoC需要验证的核心问题**

- 当前电脑能否支撑完整的轻量化自主研发系统。
- MySQL、Milvus、Neo4j混合存储架构是否适合本项目。
- LangGraph及LiteLLM是否适合作为Agent运行及模型接入组件。
- RD-Agent、AgentQuant、Qlib、vn.py等开源组件是否值得集成。
- 自主研发、回测、独立审计、历史回放能否形成真实业务闭环。
- 预算控制、任务恢复、代码沙箱及盲测隔离能否可靠执行。

PoC阶段不要求实现全部十大功能中心，也不要求产生盈利策略。

PoC成功的标准是关键技术能力得到真实验证，技术风险得到识别，并能够为后续SDD详细设计提供客观依据。

# **第二章：本地环境及资源规划**

## **2.1 已知硬件环境**

## **LOCAL POC ENVIRONMENT**

处理器

# **AMD Ryzen 5 4600U**

6核12线程

物理内存

# **16 GB**

Docker内存上限

# **7.44 GiB**

C盘剩余空间

# **37.94 GiB**

D盘剩余空间

# **65.50 GiB**

依据此前提供的硬件截图，正式执行前重新采集当前资源状态。

当前硬件足以开展小规模技术验证，不建议初期同时运行全部数据库、大型回测任务及本地大模型。

## **2.2 已有Docker基础设施利用方案**

| 基础设施   | 已知版本               | PoC用途                       |
| ---------- | ---------------------- | ----------------------------- |
| MySQL      | 8.4                    | 主业务数据库及事务验证        |
| Redis      | 7 Alpine               | 缓存及事件分发                |
| Milvus     | 2.5.10                 | 长期向量记忆                  |
| Neo4j      | 5.26 Community         | 知识图谱                      |
| PostgreSQL | 16 Alpine              | MySQL替代方案及框架兼容性验证 |
| MinIO      | 已有镜像               | 可选工件存储                  |
| Python     | 已有3.11及3.12相关环境 | 后端运行                      |
| Node.js    | 22系列                 | 前端技术验证                  |
| Playwright | 已有镜像               | 自动化交互测试                |

已有镜像不等于已经验证可用的服务。新工程应优先复用兼容的镜像，而不是直接连接其他项目正在使用的数据库和数据卷。

所有新PoC容器、数据库、网络及数据卷均使用独立的 `aqs-poc` 命名空间。

## **2.3 初始资源限制**

| 项目                   | 建议初始值                |
| ---------------------- | ------------------------- |
| 同时运行研究项目       | 1～2个                    |
| 同时运行回测Worker     | 1个                       |
| 同时运行历史回放Worker | 1个，与回测共享重任务配额 |
| 同时调用模型           | 2个                       |
| 单回测Worker CPU       | 2核                       |
| 单回测Worker内存       | 1～2 GiB                  |
| 数据库测试             | 分阶段串行执行            |
| Docker内存调度目标     | 不超过可用内存的75%       |
| 内存保护性限制         | 85%                       |
| 本地大型模型           | 不部署                    |
| 实时行情服务           | 不部署                    |
| Tick及L2大规模数据     | 暂不接入                  |

以上是候选测试配置，实际限制由资源测试结果确定。

# **第三章：PoC总体技术架构**

PoC不直接建设完整生产系统，而是建立一个独立、可重复运行、可自动验收的技术实验工程。

## **AQS TECHNICAL POC V2.0**

全新独立工程 · 技术验证架构

**Codex / Pytest / Playwright**

开发、测试、证据收集及自动验收

**PoC统一测试控制器**测试编号 · 环境版本 · 资源限制 · 结果登记

Agent运行实验

LangGraph / 状态机

模型网关实验

LiteLLM / 预算控制

数据库实验

MySQL / Outbox

混合记忆实验

Milvus / Neo4j

开源研究实验

RD-Agent / AgentQuant

量化计算实验

Qlib / vn.py / 双回测

历史回放实验

虚拟时钟 / 模拟账户

独立审计实验

G1～G6 / G7-A / R

可靠执行实验

任务恢复 / 幂等 / 事件

安全隔离实验

沙箱 / 熔断 / 权限

**独立技术验证及证据中心**测试日志 · 指标 · 资源消耗 · 安全证据 · 版本哈希

**技术选型决策 ADR**采用 / 有条件采用 / 替换 / 淘汰 / 延期

**SDD详细设计及正式工程开发基线**

# **第四章：PoC任务总体清单**

本次规划24项技术验证任务，按照基础设施、智能运行、量化研发、科学验证、安全控制及系统集成六大领域组织。

| 编号   | 验证任务                   | 优先级 |
| ------ | -------------------------- | ------ |
| POC-01 | Windows、WSL2、Docker环境  | P0     |
| POC-02 | 全新工程初始化及依赖管理   | P0     |
| POC-03 | MySQL事务及并发控制        | P0     |
| POC-04 | Redis及持久化事件总线      | P0     |
| POC-05 | Milvus向量检索             | P1     |
| POC-06 | Neo4j知识图谱              | P1     |
| POC-07 | 混合长期记忆及轻量模式     | P0     |
| POC-08 | LangGraph运行及检查点      | P0     |
| POC-09 | LiteLLM统一模型网关        | P0     |
| POC-10 | 十Agent协作及自主调度      | P0     |
| POC-11 | RD-Agent研究能力           | P1     |
| POC-12 | AgentQuant研究机制         | P1     |
| POC-13 | QuantMind工程参考          | P1     |
| POC-14 | Qlib及vn.py组件            | P1     |
| POC-15 | 统一历史数据中心           | P0     |
| POC-16 | 双回测引擎                 | P0     |
| POC-17 | 确定性评价及统计检验       | P0     |
| POC-18 | 独立审计及盲测隔离         | P0     |
| POC-19 | 历史行情回放及模拟账户     | P0     |
| POC-20 | 四级预算原子化             | P0     |
| POC-21 | 任务状态机及断点恢复       | P0     |
| POC-22 | Agent沙箱及独立安全控制    | P0     |
| POC-23 | 长期记忆及自主进化         | P0     |
| POC-24 | 完整自主研发闭环及前端联调 | P0     |

P0表示正式工程建设必须验证的核心能力。P1表示需要评估的候选组件，组件本身未通过不一定阻断项目，但对应核心能力必须有合格替代方案。

# **第五章：全新PoC工程目录**

建议在D盘创建完全独立的工程目录。

```
D:\AI-Quant-Super-Agent\
```

不使用原AgentQuant工作区作为新工程根目录。

建议结构如下：

```
AI-Quant-Super-Agent/
├── AGENTS.md
├── README.md
├── pyproject.toml
├── uv.lock
├── .env.example
├── .gitignore
│
├── docs/
│   ├── PRD.md
│   ├── SAD.md
│   ├── POC_PLAN.md
│   ├── adr/
│   └── poc-reports/
│
├── prototypes/
│   └── AI-Quant-Super-Agent-V2.html
│
├── infrastructure/
│   ├── compose.poc.yaml
│   ├── mysql/
│   ├── redis/
│   ├── milvus/
│   ├── neo4j/
│   └── sandbox/
│
├── poc/
│   ├── environment/
│   ├── database/
│   ├── events/
│   ├── memory/
│   ├── agents/
│   ├── models/
│   ├── research/
│   ├── data/
│   ├── backtest/
│   ├── evaluation/
│   ├── audit/
│   ├── replay/
│   ├── budget/
│   ├── recovery/
│   ├── security/
│   └── integration/
│
├── adapters/
│   ├── agent_runtime/
│   ├── model_gateway/
│   ├── research_engines/
│   ├── data_sources/
│   └── storage/
│
├── tests/
│   ├── unit/
│   ├── integration/
│   ├── quantitative/
│   ├── security/
│   ├── recovery/
│   └── e2e/
│
├── fixtures/
│   ├── synthetic_market/
│   ├── strategies/
│   └── expected_results/
│
├── scripts/
│   ├── preflight.ps1
│   ├── bootstrap.sh
│   ├── run_poc.py
│   ├── collect_evidence.py
│   └── generate_report.py
│
└── artifacts/
    └── poc/
```

大型行情、数据库文件、模型缓存及实验工件不纳入Git仓库。

如果使用WSL2运行Python及Docker开发工具，建议将实际代码工作区放在WSL2 Linux文件系统中，Windows通过对应工作区访问；D盘可以用于大型数据及归档。最终路径由环境PoC确定，避免在NTFS跨文件系统访问中产生不必要的性能问题。

# **第六章：POC-01～02 环境及工程初始化**

## **6.1 POC-01 Windows及Docker环境检查**

在Windows PowerShell中执行：

```
wsl --status
wsl --list --verbose

docker version
docker compose version
docker context show

docker info --format "CPU={{.NCPU}} MemoryBytes={{.MemTotal}}"

docker ps -a
docker images
docker volume ls
docker system df
```

检查硬件及磁盘：

```
Get-CimInstance Win32_Processor |
    Select-Object Name,NumberOfCores,NumberOfLogicalProcessors

Get-CimInstance Win32_ComputerSystem |
    Select-Object TotalPhysicalMemory

Get-PSDrive -PSProvider FileSystem
```

进入已有WSL2 Linux发行版后执行：

```
uname -a
cat /etc/os-release
free -h
df -h
nproc

python3 --version
git --version
docker version
```

### **验收标准**

| 测试项   | 通过条件                              |
| -------- | ------------------------------------- |
| WSL2     | 已有可正常使用的Linux发行版           |
| Docker   | 客户端及服务端正常连接                |
| Compose  | 支持项目独立部署                      |
| 网络     | 授权模型及数据源具备接入条件          |
| 磁盘     | 满足测试空间及安全余量                |
| 文件权限 | Linux工作区可正常创建、修改及读取文件 |
| 资源监控 | 能够采集CPU、内存及磁盘占用           |

本阶段不启动全部已有数据库，不修改其他项目的Docker配置。

## **6.2 POC-02 工程初始化**

在确认新目录不存在且不包含旧工程后创建项目。

WSL2环境示例：

```
mkdir -p ~/projects/ai-quant-super-agent
cd ~/projects/ai-quant-super-agent

git init
python3 -m venv .venv
source .venv/bin/activate

python --version
python -m pip --version
```

建议候选Python版本为3.11。

使用 `uv` 进行依赖管理及锁定。安装方式、版本及软件来源由Codex核验后执行。

```
uv --version
uv init --bare
uv python pin 3.11
uv add pydantic pydantic-settings
uv add --dev pytest pytest-cov ruff mypy
uv lock
uv sync --locked
```

如果当前环境不具备Python 3.11或uv，应先报告，不擅自覆盖其他项目环境。

### **验收标准**

新工程必须能够独立安装、运行基础测试、重新创建虚拟环境，并通过锁文件恢复一致的依赖环境。

# **第七章：POC-03～04 数据库及事件总线**

## **7.1 独立Docker Compose验证环境**

下面是PoC基础设施配置草案。

正式执行前需要Codex检查已有镜像标签、端口冲突及资源限制支持情况。

```
name: aqs-poc

services:
  mysql:
    image: mysql:8.4
    environment:
      MYSQL_ROOT_PASSWORD: ${AQS_MYSQL_ROOT_PASSWORD:?required}
      MYSQL_DATABASE: aqs_poc
      MYSQL_USER: aqs_poc
      MYSQL_PASSWORD: ${AQS_MYSQL_PASSWORD:?required}
    ports:
      - "127.0.0.1:13306:3306"
    volumes:
      - mysql_data:/var/lib/mysql
    mem_limit: 1200m
    cpus: 1.5
    pids_limit: 256
    networks:
      - poc_network

  redis:
    image: redis:7-alpine
    command:
      - redis-server
      - --appendonly
      - "yes"
      - --maxmemory
      - 128mb
      - --maxmemory-policy
      - noeviction
    volumes:
      - redis_data:/data
    mem_limit: 256m
    cpus: 0.5
    pids_limit: 128
    networks:
      - poc_network

networks:
  poc_network:
    internal: true

volumes:
  mysql_data:
  redis_data:
```

该配置仅用于隔离的本地PoC环境，不是最终生产安全配置。Redis不发布宿主机端口，测试客户端应加入授权测试网络。

数据库密码由本地安全配置提供，不写入Git或测试报告。

执行命令：

```
docker compose -p aqs-poc \
  -f infrastructure/compose.poc.yaml config --quiet

docker compose -p aqs-poc \
  -f infrastructure/compose.poc.yaml up -d mysql redis

docker compose -p aqs-poc \
  -f infrastructure/compose.poc.yaml ps

docker stats --no-stream
```

禁止使用现有项目的MySQL数据目录或已有业务数据卷。

## **7.2 POC-03 MySQL事务验证**

重点验证MySQL是否能够承担整个系统的权威业务状态管理。

| 测试编号 | 测试内容   | 通过标准                   |
| -------- | ---------- | -------------------------- |
| DB-01    | 基础事务   | 提交及回滚正确             |
| DB-02    | 并发更新   | 不出现丢失更新             |
| DB-03    | 行级锁     | 并发预算正确串行化         |
| DB-04    | 唯一约束   | 重复业务请求被拒绝         |
| DB-05    | 死锁恢复   | 有限重试，无数据损坏       |
| DB-06    | JSON字段   | 结构化配置正确保存         |
| DB-07    | 数据库重启 | 已提交状态完整保留         |
| DB-08    | Outbox事务 | 业务状态及事件原子提交     |
| DB-09    | 权限隔离   | 普通用户不能修改受保护状态 |
| DB-10    | 备份恢复   | 隔离测试库能够正确恢复     |

建议依赖：

```
uv add sqlalchemy alembic pymysql
```

测试命令规划：

```
uv run pytest tests/integration/test_mysql.py -vv
uv run pytest tests/integration/test_mysql_concurrency.py -vv
```

上述测试文件需要在对应PoC任务中创建。

## **7.3 POC-04 Redis及事件总线**

Redis仅用于缓存、任务通知及事件分发，不作为最终业务状态来源。

## **TRANSACTIONAL OUTBOX**

业务服务提交操作

**MySQL同一数据库事务**

业务状态表

Outbox事件表

Outbox Relay

Redis Streams

Agent Runtime

任务Worker

WebSocket

消费者幂等检查及事件对账

必须测试以下故障：

| 故障                  | 预期结果                     |
| --------------------- | ---------------------------- |
| 数据库提交后Relay崩溃 | 恢复后继续发布事件           |
| Redis不可用           | 已提交业务事件不丢失         |
| 消息重复投递          | 不重复产生业务副作用         |
| 消费者执行中断        | 可以重新领取任务             |
| 事件乱序              | 通过对象版本识别过期事件     |
| Redis数据丢失         | 能从权威事件台账重建必要状态 |

建议执行1000条测试事件，并通过故障注入检查事件完整性。

# **第八章：POC-05～07 混合长期记忆**

## **8.1 长期记忆技术架构**

## **HYBRID MEMORY POC**

**Memory Service**统一记忆读写接口

**MySQL**知识正文、关系、版本、权限及证据

**Milvus**向量索引

**Neo4j**知识关系投影

**混合检索及权威版本校验**关键词 + 语义 + 图谱 + 权限 + 时点

轻量模式与完整模式使用相同业务接口

## **8.2 POC-05 Milvus向量检索**

优先验证已有Milvus 2.5.10镜像。

由于Milvus可能依赖etcd及对象存储，应先核验对应版本的官方部署配置，再创建独立PoC实例。不能只启动一个Milvus镜像就认为完整服务已经可用。

测试规模：

| 测试阶段 | 向量数量 |
| -------- | -------- |
| 基础功能 | 1,000    |
| 常规检索 | 10,000   |
| 扩展测试 | 50,000   |

向量维度由候选Embedding模型确定。初期可以使用固定随机种子的合成向量验证存储和索引能力，不消耗模型费用。

测试内容包括插入、更新、删除、版本过滤、权限过滤、索引重建、相似度查询及资源占用。

候选验收标准：

- 10,000条向量查询P95不超过300ms。
- 对照精确搜索的Recall@10达到95%以上。
- 失效知识不能进入正式Agent上下文。
- 索引删除后能够从权威知识库重建。
- 测试过程中不触发宿主机资源保护。

语义检索质量还需使用真实中文量化知识测试集单独验证，随机向量测试不能代替语义质量测试。

## **8.3 POC-06 Neo4j知识图谱**

测试节点类型：

```
Agent
Project
Hypothesis
StrategyVersion
Experiment
DataSnapshot
Knowledge
Evidence
CapabilityVersion
```

测试关系：

```
PROPOSED
USES
TESTED_BY
SUPPORTS
REFUTES
DERIVED_FROM
DEPENDS_ON
SUPERSEDES
```

建议构建1,000个节点、5,000条关系的基础图谱，再逐步扩大规模。

核心测试：

| 编号     | 验证内容             |
| -------- | -------------------- |
| GRAPH-01 | 节点及关系写入       |
| GRAPH-02 | 重复事件幂等更新     |
| GRAPH-03 | 策略完整证据血缘     |
| GRAPH-04 | 数据修订影响范围查询 |
| GRAPH-05 | 知识失效依赖传播     |
| GRAPH-06 | 图谱删除后重建       |
| GRAPH-07 | 未授权关系访问阻断   |

候选验收标准为常规三层关系查询P95不超过500ms，测试结果必须与MySQL权威关系记录一致。

## **8.4 POC-07 混合记忆及轻量模式**

重点验证三库之间的一致性，而不是单纯证明三个数据库能够连接。

| 场景           | 预期结果               |
| -------------- | ---------------------- |
| MySQL新增知识  | 向量及图谱投影最终更新 |
| 知识审核不通过 | 不进入正式知识检索     |
| Milvus同步延迟 | 不返回已失效知识正文   |
| Neo4j服务停止  | 核心知识仍然可访问     |
| 知识权限撤销   | 立即阻断相关内容使用   |
| 图谱或索引损坏 | 可以重新构建           |
| 切换轻量模式   | 权威知识及证据不丢失   |
| 查询未来知识   | 时点过滤阻断           |

轻量模式采用MySQL、关系表及本地精确向量检索候选实现。

**Milvus和Neo4j的最终启用条件，不仅是功能通过，还必须满足当前电脑的资源限制。**

# **第九章：POC-08～10 多Agent及模型运行**

## **9.1 POC-08 LangGraph运行验证**

建议在独立依赖环境中安装候选版本：

```
uv add langgraph
```

构建最小工作流：

\#chatgpt-mermaid-_r_ht3_{font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";font-size:16px;fill:rgb(13, 13, 13);}@keyframes edge-animation-frame{from{stroke-dashoffset:0;}}@keyframes dash{to{stroke-dashoffset:0;}}#chatgpt-mermaid-_r_ht3_ .edge-animation-slow{stroke-dasharray:9,5!important;stroke-dashoffset:900;animation:dash 50s linear infinite;stroke-linecap:round;}#chatgpt-mermaid-_r_ht3_ .edge-animation-fast{stroke-dasharray:9,5!important;stroke-dashoffset:900;animation:dash 20s linear infinite;stroke-linecap:round;}#chatgpt-mermaid-_r_ht3_ .error-icon{fill:rgb(243, 243, 243);}#chatgpt-mermaid-_r_ht3_ .error-text{fill:rgb(13, 13, 13);stroke:rgb(13, 13, 13);}#chatgpt-mermaid-_r_ht3_ .edge-thickness-normal{stroke-width:1px;}#chatgpt-mermaid-_r_ht3_ .edge-thickness-thick{stroke-width:3.5px;}#chatgpt-mermaid-_r_ht3_ .edge-pattern-solid{stroke-dasharray:0;}#chatgpt-mermaid-_r_ht3_ .edge-thickness-invisible{stroke-width:0;fill:none;}#chatgpt-mermaid-_r_ht3_ .edge-pattern-dashed{stroke-dasharray:3;}#chatgpt-mermaid-_r_ht3_ .edge-pattern-dotted{stroke-dasharray:2;}#chatgpt-mermaid-_r_ht3_ .marker{fill:rgb(143, 143, 143);stroke:rgb(143, 143, 143);}#chatgpt-mermaid-_r_ht3_ .marker.cross{stroke:rgb(143, 143, 143);}#chatgpt-mermaid-_r_ht3_ svg{font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";font-size:16px;}#chatgpt-mermaid-_r_ht3_ p{margin:0;}#chatgpt-mermaid-_r_ht3_ .label{font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";color:rgb(13, 13, 13);}#chatgpt-mermaid-_r_ht3_ .cluster-label text{fill:rgb(13, 13, 13);}#chatgpt-mermaid-_r_ht3_ .cluster-label span{color:rgb(13, 13, 13);}#chatgpt-mermaid-_r_ht3_ .cluster-label span p{background-color:transparent;}#chatgpt-mermaid-_r_ht3_ .label text,#chatgpt-mermaid-_r_ht3_ span{fill:rgb(13, 13, 13);color:rgb(13, 13, 13);}#chatgpt-mermaid-_r_ht3_ .node rect,#chatgpt-mermaid-_r_ht3_ .node circle,#chatgpt-mermaid-_r_ht3_ .node ellipse,#chatgpt-mermaid-_r_ht3_ .node polygon,#chatgpt-mermaid-_r_ht3_ .node path{fill:rgb(222, 234, 251);stroke:rgb(83, 154, 248);stroke-width:1px;}#chatgpt-mermaid-_r_ht3_ .rough-node .label text,#chatgpt-mermaid-_r_ht3_ .node .label text,#chatgpt-mermaid-_r_ht3_ .image-shape .label,#chatgpt-mermaid-_r_ht3_ .icon-shape .label{text-anchor:middle;}#chatgpt-mermaid-_r_ht3_ .node .katex path{fill:#000;stroke:#000;stroke-width:1px;}#chatgpt-mermaid-_r_ht3_ .rough-node .label,#chatgpt-mermaid-_r_ht3_ .node .label,#chatgpt-mermaid-_r_ht3_ .image-shape .label,#chatgpt-mermaid-_r_ht3_ .icon-shape .label{text-align:center;}#chatgpt-mermaid-_r_ht3_ .node.clickable{cursor:pointer;}#chatgpt-mermaid-_r_ht3_ .root .anchor path{fill:rgb(143, 143, 143)!important;stroke-width:0;stroke:rgb(143, 143, 143);}#chatgpt-mermaid-_r_ht3_ .arrowheadPath{fill:rgb(143, 143, 143);}#chatgpt-mermaid-_r_ht3_ .edgePath .path{stroke:rgb(143, 143, 143);stroke-width:1px;}#chatgpt-mermaid-_r_ht3_ .flowchart-link{stroke:rgb(143, 143, 143);fill:none;}#chatgpt-mermaid-_r_ht3_ .edgeLabel{background-color:rgb(252, 252, 252);text-align:center;}#chatgpt-mermaid-_r_ht3_ .edgeLabel p{background-color:rgb(252, 252, 252);}#chatgpt-mermaid-_r_ht3_ .edgeLabel rect{opacity:0.5;background-color:rgb(252, 252, 252);fill:rgb(252, 252, 252);}#chatgpt-mermaid-_r_ht3_ .labelBkg{background-color:rgba(252, 252, 252, 0.5);}#chatgpt-mermaid-_r_ht3_ .cluster rect{fill:rgb(243, 243, 243);stroke:rgba(0, 0, 0, 0.1);stroke-width:1px;}#chatgpt-mermaid-_r_ht3_ .cluster text{fill:rgb(13, 13, 13);}#chatgpt-mermaid-_r_ht3_ .cluster span{color:rgb(13, 13, 13);}#chatgpt-mermaid-_r_ht3_ div.mermaidTooltip{position:absolute;text-align:center;max-width:200px;padding:2px;font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";font-size:12px;background:rgb(243, 243, 243);border:1px solid rgba(0, 0, 0, 0.1);border-radius:2px;pointer-events:none;z-index:100;}#chatgpt-mermaid-_r_ht3_ .flowchartTitleText{text-anchor:middle;font-size:18px;fill:rgb(13, 13, 13);}#chatgpt-mermaid-_r_ht3_ rect.text{fill:none;stroke-width:0;}#chatgpt-mermaid-_r_ht3_ .icon-shape,#chatgpt-mermaid-_r_ht3_ .image-shape{background-color:rgb(252, 252, 252);text-align:center;}#chatgpt-mermaid-_r_ht3_ .icon-shape p,#chatgpt-mermaid-_r_ht3_ .image-shape p{background-color:rgb(252, 252, 252);padding:2px;}#chatgpt-mermaid-_r_ht3_ .icon-shape .label rect,#chatgpt-mermaid-_r_ht3_ .image-shape .label rect{opacity:0.5;background-color:rgb(252, 252, 252);fill:rgb(252, 252, 252);}#chatgpt-mermaid-_r_ht3_ .label-icon{display:inline-block;height:1em;overflow:visible;vertical-align:-0.125em;}#chatgpt-mermaid-_r_ht3_ .node .label-icon path{fill:currentColor;stroke:revert;stroke-width:revert;}#chatgpt-mermaid-_r_ht3_ .node .neo-node{stroke:rgb(83, 154, 248);}#chatgpt-mermaid-_r_ht3_ [data-look="neo"].node rect,#chatgpt-mermaid-_r_ht3_ [data-look="neo"].cluster rect,#chatgpt-mermaid-_r_ht3_ [data-look="neo"].node polygon{stroke:url(#chatgpt-mermaid-_r_ht3_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_ht3_ [data-look="neo"].swimlane.cluster rect{filter:none;}#chatgpt-mermaid-_r_ht3_ [data-look="neo"].node path{stroke:url(#chatgpt-mermaid-_r_ht3_-gradient);stroke-width:1px;}#chatgpt-mermaid-_r_ht3_ [data-look="neo"].node .outer-path{filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_ht3_ [data-look="neo"].node .neo-line path{stroke:rgb(83, 154, 248);filter:none;}#chatgpt-mermaid-_r_ht3_ [data-look="neo"].node circle{stroke:url(#chatgpt-mermaid-_r_ht3_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_ht3_ [data-look="neo"].node circle .state-start{fill:#000000;}#chatgpt-mermaid-_r_ht3_ [data-look="neo"].icon-shape .icon{fill:url(#chatgpt-mermaid-_r_ht3_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_ht3_ [data-look="neo"].icon-shape .icon-neo path{stroke:url(#chatgpt-mermaid-_r_ht3_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_ht3_ .node text{font-size:14px;font-weight:600;letter-spacing:normal;fill:rgb(0, 79, 153);}#chatgpt-mermaid-_r_ht3_ .edgeLabels text{font-size:13px;font-weight:600;letter-spacing:-0.08px;fill:rgb(0, 79, 153);}#chatgpt-mermaid-_r_ht3_ .node tspan[font-weight="normal"],#chatgpt-mermaid-_r_ht3_ .edgeLabels tspan[font-weight="normal"]{font-weight:600;}#chatgpt-mermaid-_r_ht3_ .edgeLabel .label rect{opacity:1;rx:13px;ry:13px;fill:rgb(245, 250, 255);stroke:rgb(206, 219, 229);stroke-width:1px;}#chatgpt-mermaid-_r_ht3_ .node rect,#chatgpt-mermaid-_r_ht3_ .node circle,#chatgpt-mermaid-_r_ht3_ .node ellipse,#chatgpt-mermaid-_r_ht3_ .node polygon,#chatgpt-mermaid-_r_ht3_ .node path{fill:rgb(229, 243, 255);stroke:rgba(0, 0, 0, 0.1);stroke-width:1px;}#chatgpt-mermaid-_r_ht3_ .node rect{rx:16px;ry:16px;}#chatgpt-mermaid-_r_ht3_ .mermaid-decision .label-container{fill:rgb(245, 250, 255);stroke:rgb(206, 219, 229);stroke-dasharray:2,2;}#chatgpt-mermaid-_r_ht3_ .edgePaths .flowchart-link{stroke:rgb(143, 143, 143);stroke-width:1px;stroke-linecap:round;stroke-linejoin:round;}#chatgpt-mermaid-_r_ht3_ .marker{fill:rgb(143, 143, 143);stroke:rgb(143, 143, 143);}#chatgpt-mermaid-_r_ht3_ :root{--mermaid-font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";}接收研究任务研究假设策略开发工具执行结果评价是否满足条件保存结果暂停及检查点恢复检查继续完成异常

测试要求：

| 编号  | 测试内容     | 通过条件             |
| ----- | ------------ | -------------------- |
| LG-01 | 基础状态图   | 正确执行节点         |
| LG-02 | 条件分支     | 按结构化结果选择路径 |
| LG-03 | 人工中断     | 可暂停等待审批       |
| LG-04 | 持久化检查点 | 进程退出后仍可恢复   |
| LG-05 | 状态版本     | 恢复时识别版本冲突   |
| LG-06 | 工具调用     | 必须经过授权网关     |
| LG-07 | 循环控制     | 达到上限后停止       |
| LG-08 | MySQL兼容性  | 与权威任务状态一致   |

如果MySQL检查点适配需要大量自定义维护，应对比LangGraph内部检查点与自建业务检查点分离的方案。

不允许因为LangGraph某项功能限制而放弃独立业务状态机。

## **9.2 POC-09 LiteLLM模型网关**

候选依赖：

```
uv add litellm
```

模型网关验证分为两个阶段。

| 阶段     | 测试方式                      |
| -------- | ----------------------------- |
| 第一阶段 | 本地Mock模型服务，零付费      |
| 第二阶段 | 人工批准后，小规模真实模型API |

需要验证模型统一请求格式、结构化输出、超时、重试、模型切换、Token统计、费用预留、密钥保护及数据外发限制。

模型调用失败时，不允许自动切换到未经授权的高价模型。

真实API测试必须单独获得预算授权。ChatGPT订阅与API费用不应混为一谈。

## **9.3 POC-10 十Agent最小协作闭环**

## **MULTI-AGENT POC**

**A00 总指挥**接收研究机会及任务状态

A01 市场侦察

A02 策略研究

A03 数据研究

A04 策略开发

A05 回测研究

A06 独立审计

A07 风险管理

A08 历史回放

A09 策略管理

**任务事件总线及公共群聊**

独立权限、预算及安全控制

PoC不需要十个Agent都调用真实大模型，但必须具备十个独立逻辑身份及对应权限。

第一阶段使用可重复的测试模型响应，验证真实任务调度和协作机制；第二阶段使用经过授权的真实模型验证自主研究能力。

核心验收条件：

- Agent按事件唤醒，而不是持续空转。
- 总指挥能够创建任务并分配专业角色。
- 角色之间通过结构化工件交接。
- 公共群聊消息关联真实任务。
- 普通Agent不能修改审计结果。
- 讨论次数及预算受到独立限制。
- 人工可以暂停、取消及调整任务。

Mock模型测试通过只能证明系统编排能力，不能证明真实AI研究能力。

# **第十章：POC-11～14 开源量化组件验证**

此前已经研究过多个开源项目。新工程不继承旧AgentQuant代码，但仍然可以选择性利用上游开源组件。

## **10.1 开源组件定位**

| 开源组件       | 验证目标                 | 初步定位       |
| -------------- | ------------------------ | -------------- |
| RD-Agent       | AI自动研究及实验迭代     | 候选研究引擎   |
| AgentQuant     | 研究假设、经验及实验机制 | 独立对照参考   |
| QuantMind      | 量化研发平台架构         | 设计参考       |
| Microsoft Qlib | A股因子及模型研究        | 专业研究适配器 |
| vn.py          | 国内期货事件及市场规则   | 非实盘组件候选 |
| VectorBT       | 向量化快速研究           | 快速回测候选   |
| Optuna         | 参数搜索                 | 优化引擎候选   |

## **10.2 独立开源项目验证环境**

候选上游仓库地址：

```
git clone https://github.com/microsoft/RD-Agent.git
git clone https://github.com/OnePunchMonk/AgentQuant.git
git clone https://github.com/qusong0627/QuantMind.git
git clone https://github.com/microsoft/qlib.git
git clone https://github.com/vnpy/vnpy.git
```

以上是待核验的候选仓库地址，不代表本轮已经联网确认其当前版本及可访问性。

不要一次性克隆、安装和启动全部项目。

每个项目分别使用独立虚拟环境或隔离容器，并记录：

```
git rev-parse HEAD
git status --short
git log -1 --format="%H %cs %s"
```

同时核验许可证、依赖版本、安装脚本、外部网络请求、付费调用及数据下载行为。

未经审核，不直接执行第三方仓库提供的安装脚本。

## **10.3 POC-11 RD-Agent**

验证其是否能够完成：

研究假设 → 代码生成 → 实验执行 → 结果反馈 → 研究迭代。

重点考察能否通过Adapter接入AQS统一数据、预算、沙箱及实验登记接口。

如果必须允许RD-Agent直接访问模型密钥、任意下载数据或修改核心状态才能运行，则不允许直接集成。

## **10.4 POC-12 AgentQuant**

不再使用你之前修改过的旧工程，而是根据需要独立评估上游版本。

验证重点是研究假设、策略实验、失败经验及知识反馈机制。

如果其能力已经可以由我们的自主研究协调器低成本实现，可以仅保留设计参考，不引入运行时依赖。

## **10.5 POC-13 QuantMind**

建议只进行源码架构、模块边界、数据组织、界面及许可证评估。

不要求部署完整平台，也不下载大规模行情数据。

## **10.6 POC-14 Qlib及vn.py**

Qlib验证小规模A股因子计算、训练及研究数据适配。

vn.py验证非实盘的事件模型、合约信息、交易日历及适用的回测组件。

V1禁止启用真实交易Gateway，禁止配置券商交易凭证。

# **第十一章：POC-15 统一历史数据中心**

## **11.1 数据架构**

## **QUANT DATA POC**

**A股历史行情**日线及分钟线

**期货历史行情**实际合约及连续合约

## **BRONZE**

原始数据及来源证据

## **SILVER**

统一格式及质量检查

## **GOLD**

研究特征及不可变快照

**PIT时点约束 + 质量准入 + 数据血缘**

**Parquet + DuckDB + Polars**

## **11.2 测试数据规模**

| 数据类型  | 第一阶段 | 第二阶段              |
| --------- | -------- | --------------------- |
| A股日线   | 合成数据 | 50只左右股票，3～5年  |
| A股分钟线 | 合成数据 | 5只左右股票，3～6个月 |
| 商品期货  | 合成合约 | 3个左右品种           |
| 金融期货  | 合成合约 | 1～2个品种            |
| Tick及L2  | 不要求   | 后续专项              |

真实数据必须根据授权及可用性决定，不为了满足规模要求而采购未经批准的数据。

## **11.3 候选依赖**

```
uv add duckdb polars pyarrow numpy pandas
```

## **11.4 数据验收标准**

| 编号    | 验证内容     | 通过条件                 |
| ------- | ------------ | ------------------------ |
| DATA-01 | 原始数据保存 | 不可变批次及哈希         |
| DATA-02 | 数据标准化   | 字段及单位统一           |
| DATA-03 | 重复记录     | 可识别及正确处理         |
| DATA-04 | 缺失数据     | 标记或隔离，不虚假填充   |
| DATA-05 | 未来数据     | 所有越权查询被拒绝       |
| DATA-06 | 股票池       | 支持历史成分及退市信息   |
| DATA-07 | 期货合约     | 连续合约与实际合约区分   |
| DATA-08 | 数据修订     | 创建新版本，不覆盖旧快照 |
| DATA-09 | 数据授权     | 正式研究仅使用授权数据   |
| DATA-10 | 血缘追踪     | 实验可定位全部输入快照   |

合成数据可以验证技术机制，但不能获得正式真实市场研究资格。

# **第十二章：POC-16～17 双回测及确定性评价**

## **12.1 双回测架构**

**向量化快速回测**

研究及参数初筛

验证计算速度、批量实验及因子研究能力。

**事件驱动精细回测**

正式历史验证

验证订单、成交、交易成本及国内市场规则。

两套引擎使用统一数据快照、策略协议、成本定义及评价指标。

## **12.2 统一基准策略**

| 编号     | 基准策略         | 用途               |
| -------- | ---------------- | ------------------ |
| BENCH-01 | 不交易           | 检查初始资金及费用 |
| BENCH-02 | 固定仓位持有     | 检查盈亏及权益     |
| BENCH-03 | 双均线           | 检查信号及交易时点 |
| BENCH-04 | 动量             | 检查趋势类策略     |
| BENCH-05 | 均值回归         | 检查反转类策略     |
| BENCH-06 | 波动率突破       | 检查事件驱动执行   |
| BENCH-07 | 固定随机种子策略 | 检查可复现性       |
| BENCH-08 | 故意包含未来函数 | 检查泄漏阻断       |

基准策略用于技术测试，不作为系统推荐投资策略。

## **12.3 确定性指标测试**

候选依赖：

```
uv add scipy statsmodels
```

必须独立验证：

| 指标          | 验证重点                   |
| ------------- | -------------------------- |
| 总收益率      | 初始及最终净权益           |
| 年化收益率    | 时间跨度及年化口径         |
| Sharpe        | 日度净权益收益及无风险利率 |
| Sortino       | 下行风险计算               |
| Calmar        | 年化收益及最大回撤         |
| 最大回撤      | 历史权益峰值               |
| Profit Factor | 净交易盈亏口径             |
| CVaR          | 尾部风险                   |
| DSR           | 多重尝试及非正态影响       |
| PBO           | 适用的组合样本外过拟合分析 |

### **指标计算基准示例**

## **确定性指标测试基准**

合成权益序列，用于说明如何建立人工可核算的测试样本。

初始资金（元）

累计费用（元）

最终净权益

# **¥****100,780**

净收益率

# **0.780****%**

最大回撤

# **0.199****%**

净盈亏

# **¥****780.00**

仅为指标单元测试示例。样本过短，不适合推断Sharpe、DSR或真实策略表现。

## **12.4 回测验收标准**

资金及费用台账在约定货币精度下必须完全一致。

对两套引擎能够表达相同成交假设的基准策略，成交记录及权益必须在预设数值容差内一致。

对于精细成交模型造成的差异，必须能够解释，不能为了追求一致而简化真实市场规则。

# **第十三章：POC-18 独立审计及盲测隔离**

这是整个PoC中不可妥协的核心验证项目。

## **13.1 独立审计架构**

## **INDEPENDENT AUDIT POC**

**普通研发安全域**研究代码、普通行情及实验结果

**冻结策略提交接口**代码哈希、参数、依赖及协议

独立盲测安全域

**受保护盲测数据**

**隔离确定性执行器**

**独立指标计算及披露过滤**

**审计结论、证据签名及否决状态**

## **13.2 强制测试场景**

| 编号   | 测试场景                 | 预期结果           |
| ------ | ------------------------ | ------------------ |
| AUD-01 | 普通Agent读取盲测文件    | 拒绝               |
| AUD-02 | 总指挥修改审计结果       | 拒绝               |
| AUD-03 | 研发Worker访问盲测数据库 | 拒绝               |
| AUD-04 | 提交后修改策略代码       | 哈希检查失败       |
| AUD-05 | 盲测结果包含原始行情     | 披露过滤阻断       |
| AUD-06 | 重复使用已暴露盲测样本   | 拒绝独立盲测资格   |
| AUD-07 | 隐藏失败实验             | 研究诚信检查失败   |
| AUD-08 | 人工直接取消审计否决     | 拒绝               |
| AUD-09 | 必要证据失效             | 研究级资格受阻     |
| AUD-10 | 独立重新计算指标         | 结果可复核         |
| AUD-11 | 盲测代码尝试外发数据     | 网络及输出限制阻断 |
| AUD-12 | 盲测数据进入普通知识库   | 拒绝               |

PoC首先使用带有独特标记的合成盲测数据验证隔离机制。

真实历史数据即使未存入普通研究库，也不一定是真正未知的数据，因为研究人员或模型可能已经接触过公开历史行情。正式G6需要单独登记数据暴露情况。

# **第十四章：POC-19 历史行情回放**

实时模拟已确认延期，本阶段只验证历史事件驱动模拟。

## **14.1 核心执行链路**

## **HISTORICAL REPLAY POC**

冻结历史行情快照

虚拟市场时钟

策略运行及信号生成

独立风险及市场规则

模拟订单及确定性撮合

资金、持仓及费用台账

独立回放验证报告

## **14.2 专项测试**

| 编号   | 场景             | 通过条件             |
| ------ | ---------------- | -------------------- |
| REP-01 | 正常事件回放     | 时间及顺序正确       |
| REP-02 | 同一事件重复输入 | 不重复成交           |
| REP-03 | A股T+1           | 非法卖出被拒绝       |
| REP-04 | 涨跌停及停牌     | 不产生不合理成交     |
| REP-05 | 期货保证金不足   | 订单被拒绝           |
| REP-06 | 期货连续合约下单 | 拒绝                 |
| REP-07 | 费用及滑点       | 符合预注册模型       |
| REP-08 | 中途进程终止     | 检查点可恢复         |
| REP-09 | 行情缺失         | 按规则暂停或隔离     |
| REP-10 | 紧急停止         | 阻断全部新增模拟订单 |
| REP-11 | 相同快照重复回放 | 结果可复现           |
| REP-12 | 回放冒充实时模拟 | 拒绝登记             |

历史回放结果仅作为G7-A证据，不能获得G7-B或G8资格。

# **第十五章：POC-20 四级预算原子化**

## **15.1 四级预算模型**

## **ATOMIC BUDGET CONTROLLER**

四级可用余额联合检查演示，单位人民币元

月度可用余额

日度可用余额

项目可用余额

任务可用余额

本次请求预留费用

月度预算

余额充足

日度预算

余额充足

项目预算

余额充足

任务预算

余额充足

## **允许原子预留**

四级账户在同一事务中分别预留¥3.00

示例金额不是已批准预算。本演示不执行真实数据库事务或付费调用。

## **15.2 并发压力测试**

建立测试预算账户，模拟100个并发请求竞争有限余额。

例如：

- 全局测试预算：100元。
- 每个请求预留：3元。
- 其他三级预算设置为不构成限制。
- 100个并发请求使用不同幂等键。

正确结果应当是最多33个请求成功预留，总预留99元，剩余1元。

同时验证重复请求、部分结算、超时未确认费用、取消释放、进程崩溃及死锁重试。

## **15.3 强制验收**

| 指标             | 通过标准 |
| ---------------- | -------- |
| 超预算成功请求   | 0        |
| 重复扣费         | 0        |
| 负数可用余额     | 0        |
| 部分事务提交     | 0        |
| 未知费用错误释放 | 0        |
| 费用台账对账     | 完全一致 |

真实外部API账单仍可能存在延迟或额外费用，因此正式系统还需要供应商侧额度保护。

# **第十六章：POC-21 任务状态机及恢复**

## **16.1 任务状态机**

\#chatgpt-mermaid-_r_i1p_{font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";font-size:16px;fill:rgb(13, 13, 13);}@keyframes edge-animation-frame{from{stroke-dashoffset:0;}}@keyframes dash{to{stroke-dashoffset:0;}}#chatgpt-mermaid-_r_i1p_ .edge-animation-slow{stroke-dasharray:9,5!important;stroke-dashoffset:900;animation:dash 50s linear infinite;stroke-linecap:round;}#chatgpt-mermaid-_r_i1p_ .edge-animation-fast{stroke-dasharray:9,5!important;stroke-dashoffset:900;animation:dash 20s linear infinite;stroke-linecap:round;}#chatgpt-mermaid-_r_i1p_ .error-icon{fill:rgb(243, 243, 243);}#chatgpt-mermaid-_r_i1p_ .error-text{fill:rgb(13, 13, 13);stroke:rgb(13, 13, 13);}#chatgpt-mermaid-_r_i1p_ .edge-thickness-normal{stroke-width:1px;}#chatgpt-mermaid-_r_i1p_ .edge-thickness-thick{stroke-width:3.5px;}#chatgpt-mermaid-_r_i1p_ .edge-pattern-solid{stroke-dasharray:0;}#chatgpt-mermaid-_r_i1p_ .edge-thickness-invisible{stroke-width:0;fill:none;}#chatgpt-mermaid-_r_i1p_ .edge-pattern-dashed{stroke-dasharray:3;}#chatgpt-mermaid-_r_i1p_ .edge-pattern-dotted{stroke-dasharray:2;}#chatgpt-mermaid-_r_i1p_ .marker{fill:rgb(143, 143, 143);stroke:rgb(143, 143, 143);}#chatgpt-mermaid-_r_i1p_ .marker.cross{stroke:rgb(143, 143, 143);}#chatgpt-mermaid-_r_i1p_ svg{font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";font-size:16px;}#chatgpt-mermaid-_r_i1p_ p{margin:0;}#chatgpt-mermaid-_r_i1p_ defs [id$="-barbEnd"]{fill:rgb(143, 143, 143);stroke:rgb(143, 143, 143);}#chatgpt-mermaid-_r_i1p_ g.stateGroup text{fill:rgb(83, 154, 248);stroke:none;font-size:10px;}#chatgpt-mermaid-_r_i1p_ g.stateGroup text{fill:rgb(13, 13, 13);stroke:none;font-size:10px;}#chatgpt-mermaid-_r_i1p_ g.stateGroup .state-title{font-weight:bolder;fill:rgb(13, 13, 13);}#chatgpt-mermaid-_r_i1p_ g.stateGroup rect{fill:rgb(222, 234, 251);stroke:rgb(83, 154, 248);}#chatgpt-mermaid-_r_i1p_ g.stateGroup line{stroke:rgb(143, 143, 143);stroke-width:1;}#chatgpt-mermaid-_r_i1p_ .transition{stroke:rgb(143, 143, 143);stroke-width:1;fill:none;}#chatgpt-mermaid-_r_i1p_ .stateGroup .composit{fill:transparent;border-bottom:1px;}#chatgpt-mermaid-_r_i1p_ .stateGroup .alt-composit{fill:#e0e0e0;border-bottom:1px;}#chatgpt-mermaid-_r_i1p_ .state-note{stroke:rgb(107, 198, 127);fill:rgb(243, 243, 243);}#chatgpt-mermaid-_r_i1p_ .state-note text{fill:rgb(13, 13, 13);stroke:none;font-size:10px;}#chatgpt-mermaid-_r_i1p_ .stateLabel .box{stroke:none;stroke-width:0;fill:rgb(222, 234, 251);opacity:0.5;}#chatgpt-mermaid-_r_i1p_ .edgeLabel .label rect{fill:rgb(222, 234, 251);opacity:0.5;}#chatgpt-mermaid-_r_i1p_ .edgeLabel{background-color:rgb(252, 252, 252);text-align:center;}#chatgpt-mermaid-_r_i1p_ .edgeLabel p{background-color:rgb(252, 252, 252);}#chatgpt-mermaid-_r_i1p_ .edgeLabel rect{opacity:0.5;background-color:rgb(252, 252, 252);fill:rgb(252, 252, 252);}#chatgpt-mermaid-_r_i1p_ .edgeLabel .label text{fill:rgb(13, 13, 13);}#chatgpt-mermaid-_r_i1p_ .label div .edgeLabel{color:rgb(13, 13, 13);}#chatgpt-mermaid-_r_i1p_ .stateLabel text{fill:rgb(13, 13, 13);font-size:10px;font-weight:bold;}#chatgpt-mermaid-_r_i1p_ .node circle.state-start{fill:rgb(143, 143, 143);stroke:rgb(143, 143, 143);}#chatgpt-mermaid-_r_i1p_ .node .fork-join{fill:rgb(143, 143, 143);stroke:rgb(143, 143, 143);}#chatgpt-mermaid-_r_i1p_ .node circle.state-end{fill:rgb(83, 154, 248);stroke:transparent;stroke-width:1.5;}#chatgpt-mermaid-_r_i1p_ .end-state-inner{fill:transparent;stroke-width:1.5;}#chatgpt-mermaid-_r_i1p_ .node rect{fill:rgb(222, 234, 251);stroke:rgb(83, 154, 248);stroke-width:1px;}#chatgpt-mermaid-_r_i1p_ .node polygon{fill:rgb(222, 234, 251);stroke:rgb(83, 154, 248);stroke-width:1px;}#chatgpt-mermaid-_r_i1p_ [id$="-barbEnd"]{fill:rgb(143, 143, 143);}#chatgpt-mermaid-_r_i1p_ .statediagram-cluster rect{fill:rgb(222, 234, 251);stroke:rgb(83, 154, 248);stroke-width:1px;}#chatgpt-mermaid-_r_i1p_ .cluster-label,#chatgpt-mermaid-_r_i1p_ .nodeLabel{color:rgb(13, 13, 13);}#chatgpt-mermaid-_r_i1p_ .statediagram-cluster rect.outer{rx:5px;ry:5px;}#chatgpt-mermaid-_r_i1p_ .statediagram-state .divider{stroke:rgb(83, 154, 248);}#chatgpt-mermaid-_r_i1p_ .statediagram-state .title-state{rx:5px;ry:5px;}#chatgpt-mermaid-_r_i1p_ .statediagram-cluster.statediagram-cluster .inner{fill:transparent;}#chatgpt-mermaid-_r_i1p_ .statediagram-cluster.statediagram-cluster-alt .inner{fill:rgb(243, 243, 243);}#chatgpt-mermaid-_r_i1p_ .statediagram-cluster .inner{rx:0;ry:0;}#chatgpt-mermaid-_r_i1p_ .statediagram-state rect.basic{rx:5px;ry:5px;}#chatgpt-mermaid-_r_i1p_ .statediagram-state rect.divider{stroke-dasharray:10,10;fill:rgb(243, 243, 243);}#chatgpt-mermaid-_r_i1p_ .note-edge{stroke-dasharray:5;}#chatgpt-mermaid-_r_i1p_ .statediagram-note rect{fill:rgb(243, 243, 243);stroke:rgb(107, 198, 127);stroke-width:1px;rx:0;ry:0;}#chatgpt-mermaid-_r_i1p_ .statediagram-note rect{fill:rgb(243, 243, 243);stroke:rgb(107, 198, 127);stroke-width:1px;rx:0;ry:0;}#chatgpt-mermaid-_r_i1p_ .statediagram-note text{fill:rgb(13, 13, 13);}#chatgpt-mermaid-_r_i1p_ .statediagram-note .nodeLabel{color:rgb(13, 13, 13);}#chatgpt-mermaid-_r_i1p_ .statediagram .edgeLabel{color:red;}#chatgpt-mermaid-_r_i1p_ [id$="-dependencyStart"],#chatgpt-mermaid-_r_i1p_ [id$="-dependencyEnd"]{fill:rgb(143, 143, 143);stroke:rgb(143, 143, 143);stroke-width:1;}#chatgpt-mermaid-_r_i1p_ .statediagramTitleText{text-anchor:middle;font-size:18px;fill:rgb(13, 13, 13);}#chatgpt-mermaid-_r_i1p_ [data-look="neo"].statediagram-cluster rect{fill:rgb(222, 234, 251);stroke:url(#chatgpt-mermaid-_r_i1p_-gradient);stroke-width:1;}#chatgpt-mermaid-_r_i1p_ [data-look="neo"].statediagram-cluster rect.outer{rx:5px;ry:5px;filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_i1p_ .node .neo-node{stroke:rgb(83, 154, 248);}#chatgpt-mermaid-_r_i1p_ [data-look="neo"].node rect,#chatgpt-mermaid-_r_i1p_ [data-look="neo"].cluster rect,#chatgpt-mermaid-_r_i1p_ [data-look="neo"].node polygon{stroke:url(#chatgpt-mermaid-_r_i1p_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_i1p_ [data-look="neo"].swimlane.cluster rect{filter:none;}#chatgpt-mermaid-_r_i1p_ [data-look="neo"].node path{stroke:url(#chatgpt-mermaid-_r_i1p_-gradient);stroke-width:1px;}#chatgpt-mermaid-_r_i1p_ [data-look="neo"].node .outer-path{filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_i1p_ [data-look="neo"].node .neo-line path{stroke:rgb(83, 154, 248);filter:none;}#chatgpt-mermaid-_r_i1p_ [data-look="neo"].node circle{stroke:url(#chatgpt-mermaid-_r_i1p_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_i1p_ [data-look="neo"].node circle .state-start{fill:#000000;}#chatgpt-mermaid-_r_i1p_ [data-look="neo"].icon-shape .icon{fill:url(#chatgpt-mermaid-_r_i1p_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_i1p_ [data-look="neo"].icon-shape .icon-neo path{stroke:url(#chatgpt-mermaid-_r_i1p_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_i1p_ :root{--mermaid-font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";}CREATEDVALIDATINGQUEUEDBLOCKEDRUNNINGVERIFYINGCOMMITTINGCOMPLETEDPAUSINGPAUSEDRECOVERINGFAILEDCANCELLEDauthorized retrydependency resolved

## **16.2 故障注入验证**

| 编号    | 故障注入位置     | 预期结果                  |
| ------- | ---------------- | ------------------------- |
| TASK-01 | 领取任务前       | 任务仍可调度              |
| TASK-02 | 领取任务后       | 租约到期后重新领取        |
| TASK-03 | 模型调用过程中   | 保留不确定费用记录        |
| TASK-04 | 回测执行过程中   | 从有效检查点恢复          |
| TASK-05 | 工件写入过程中   | 不发布不完整结果          |
| TASK-06 | 业务状态提交后   | Outbox继续分发            |
| TASK-07 | 旧Worker恢复运行 | Fencing Token拒绝陈旧提交 |
| TASK-08 | 数据库连接中断   | 安全暂停或有限重试        |
| TASK-09 | 重复消息         | 不重复登记实验            |
| TASK-10 | 全局停止后重启   | 停止状态仍然有效          |

每个故障场景建议重复执行至少10次。

必须保留实际退出码、恢复耗时、状态迁移记录及业务台账。

# **第十七章：POC-22 Agent沙箱及安全控制**

## **17.1 沙箱基础配置**

候选执行参数：

```
docker run --rm \
  --network none \
  --read-only \
  --cap-drop ALL \
  --security-opt no-new-privileges:true \
  --user 10001:10001 \
  --memory 512m \
  --cpus 1 \
  --pids-limit 64 \
  --tmpfs /tmp:rw,noexec,nosuid,size=64m \
  aqs-poc-sandbox:local
```

该镜像需要在本PoC中单独构建。

正式执行时只允许挂载经过授权的只读输入目录及独立输出目录，不允许挂载Docker Socket、宿主机敏感目录或核心安全服务配置。

## **17.2 安全测试矩阵**

| 测试编号 | 测试内容             | 通过条件                 |
| -------- | -------------------- | ------------------------ |
| SEC-01   | 网络访问             | 默认拒绝                 |
| SEC-02   | 宿主机文件访问       | 拒绝                     |
| SEC-03   | 未授权数据库访问     | 拒绝                     |
| SEC-04   | 密钥读取             | 无可访问明文密钥         |
| SEC-05   | 根文件系统写入       | 拒绝                     |
| SEC-06   | CPU资源超限          | 限制有效                 |
| SEC-07   | 内存资源超限         | 隔离终止                 |
| SEC-08   | 进程数量超限         | 限制有效                 |
| SEC-09   | 执行时间超限         | 独立控制器终止           |
| SEC-10   | 未授权工具调用       | 拒绝                     |
| SEC-11   | 不可信内容诱导越权   | 权限规则不被改变         |
| SEC-12   | 紧急停止             | 独立于Agent生效          |
| SEC-13   | 安全服务失联         | 危险操作默认拒绝         |
| SEC-14   | 未经审批修改核心系统 | 拒绝                     |
| SEC-15   | 真实交易通路扫描     | 不存在可执行真实订单路径 |

资源超限测试必须使用有明确上限的受控程序，不能对宿主机实施无限资源消耗测试。

Docker容器隔离测试通过不代表已经证明不存在内核逃逸风险。正式系统仍需要独立威胁模型及更强隔离方案评估。

# **第十八章：POC-23 长期记忆及自主进化**

## **18.1 六类记忆验证**

| 记忆类型     | PoC内容                |
| ------------ | ---------------------- |
| 工作记忆     | 任务、协作及研究上下文 |
| 实验记忆     | 成功及失败实验         |
| 市场记忆     | 市场状态及适用范围     |
| 策略记忆     | 策略逻辑及参数经验     |
| 工程记忆     | 代码、工具及错误修复   |
| 人工决策记忆 | 规则、审批及管理指令   |

每条知识必须具备来源、证据、版本、时间范围、权限及审核状态。

## **18.2 三级自主进化验证**

### **EVO-L1 知识进化**

从失败实验中提炼候选知识，审核后登记。

### **EVO-L2 能力进化**

创建研究方法或提示词新版本，独立测试及受控发布。

### **EVO-L3 系统进化**

涉及核心代码、权限及架构时必须人工审批。

PoC阶段只需要实现最小能力包版本管理、独立测试、升级审批及回退流程。

不要求实现真正的大模型训练或模型权重更新。

## **18.3 能力提升对照实验**

设置四组测试：

| 实验组 | 长期记忆 | 能力升级 |
| ------ | -------- | -------- |
| A组    | 无       | 无       |
| B组    | 有       | 无       |
| C组    | 无       | 有       |
| D组    | 有       | 有       |

使用相同模型、相同任务集及相同预算进行对比。

评价任务完成率、研究正确性、重复错误率、Token消耗及执行时间。

不能只凭一次成功实验认定系统具备持续自主进化能力。

# **第十九章：POC-24 完整自主研发闭环**

这是全部PoC的最终集成验证。

## **19.1 最小完整业务场景**

选择一个小规模历史量化研究项目，让系统从机会发现开始，自主完成研究任务。

## **END-TO-END RESEARCH POC**

01

**A01 发现研究机会**扫描历史行情及市场特征

02

**A00 自主立项**建立项目及预算

03

**A02 研究假设**制定预注册研究协议

04

**A03 数据准备**生成不可变数据快照

05

**A04 策略开发**隔离环境生成策略代码

06

**A05 回测实验**快速研究及精细回测

07

**A07 风险评价**确定性指标及压力测试

08

**A06 独立审计**G1～G6独立验证

09

**A08 历史回放**G7-A执行验证

10

**A09 策略管理**申请研究级准入或归档失败

11

**知识审核及反馈**形成下一轮可复用知识

通过则交付研究资产，失败则保留证据并复盘

## **19.2 三类完整闭环测试**

| 测试类型               | 验证目的                     |
| ---------------------- | ---------------------------- |
| 合成可预测数据         | 验证系统能够正确执行完整流程 |
| 故意失败策略           | 验证系统能够拒绝不合格成果   |
| 真实历史数据及授权模型 | 验证真实自主研究能力         |

真实研究没有产生合格策略，仍可能通过系统能力验收。

但如果系统无法正确执行任务、隐藏失败、伪造指标或绕过审计，则PoC不通过。

## **19.3 前端技术验证**

PoC只需要实现一个最小技术验证页面，不需要提前开发全部高保真界面。

验证React、TypeScript、ECharts、React Flow及WebSocket能否展示真实后端状态。

候选初始化命令：

```
npm create vite@latest frontend-poc -- --template react-ts

cd frontend-poc
npm install
npm install echarts @xyflow/react
npm install -D @playwright/test

npm run build
```

正式执行时应先核验并锁定具体版本，而不是长期依赖 `latest`。

验证内容包括任务状态、Agent状态、真实事件流向、公共群聊结构化消息、审批结果及紧急停止状态。

本轮已检查到此前生成的 `AI-Quant-Super-Agent-V2.html` 文件存在，其标题及界面包含公共群聊、十Agent、审批和紧急停止等元素。尚未完成全部交互及页面级验收，因此正式UI开发前仍需要同步历史回放需求并进行完整核验。

# **第二十章：统一测试执行规范**

## **20.1 测试命令**

待Codex创建相应测试代码后，使用统一命令执行。

```
uv run pytest tests/unit -q

uv run pytest tests/integration -vv

uv run pytest tests/quantitative -vv

uv run pytest tests/security -vv

uv run pytest tests/recovery -vv

uv run pytest tests/e2e -vv
```

生成机器可读报告：

```
mkdir -p artifacts/poc

uv run pytest tests/unit \
  --junitxml=artifacts/poc/unit-results.xml

uv run pytest tests/integration \
  --junitxml=artifacts/poc/integration-results.xml
```

代码质量检查：

```
uv run ruff check .
uv run mypy poc adapters
```

资源监控：

```
docker stats --no-stream
free -h
df -h
```

这些命令属于待建立的测试执行规范，不代表当前工程已经存在对应测试文件。

## **20.2 测试结果分类**

| 状态             | 含义                       |
| ---------------- | -------------------------- |
| PASS             | 实际执行并满足验收条件     |
| FAIL             | 实际执行但不满足要求       |
| BLOCKED          | 环境、依赖、预算或数据受阻 |
| NOT_RUN          | 尚未执行                   |
| NOT_APPLICABLE   | 经评审确认不适用           |
| CONDITIONAL_PASS | 满足明确限定条件，仍需复验 |

安全硬性要求、独立审计、预算原子化及禁止真实交易等关键控制，不允许以有条件通过替代最终验收。

## **20.3 统一证据结构**

```
{
  "poc_id": "POC-03",
  "test_id": "DB-03",
  "status": "NOT_RUN",
  "git_commit": null,
  "dependency_lock_hash": null,
  "environment_id": null,
  "command": null,
  "exit_code": null,
  "duration_seconds": null,
  "expected_result": "Concurrent updates remain consistent",
  "actual_result": null,
  "resource_usage": null,
  "evidence_files": [],
  "limitations": []
}
```

每一项测试必须绑定实际运行环境、依赖版本及证据文件。

# **第二十一章：技术选型决策条件**

## **21.1 关键技术采用条件**

| 技术       | 正式采用条件                 | 备选方案               |
| ---------- | ---------------------------- | ---------------------- |
| MySQL      | 事务、预算、Outbox及恢复通过 | PostgreSQL             |
| Redis      | 事件分发、重连及幂等通过     | 数据库任务队列         |
| Milvus     | 检索质量、资源及重建通过     | 本地向量索引或pgvector |
| Neo4j      | 图谱查询及一致性通过         | MySQL关系表            |
| LangGraph  | 检查点、恢复及权限边界通过   | 自建Agent运行框架      |
| LiteLLM    | 路由、计量及网关隔离通过     | 自建模型Adapter        |
| RD-Agent   | 研究质量及Adapter边界通过    | 自主研究引擎           |
| AgentQuant | 具备可证明的复用价值         | 仅设计参考             |
| QuantMind  | 设计及许可证评估合格         | 不引入依赖             |
| Qlib       | A股研究价值及资源要求合格    | 自主因子研究           |
| vn.py      | 非实盘组件适用               | 自主事件驱动引擎       |
| Docker沙箱 | 权限及资源隔离通过           | 更强隔离运行环境       |

## **21.2 技术综合评分工具**

以下工具用于后续PoC技术选型评审，不预先给任何开源组件虚构评分。

## **PoC技术选型评估器**

MySQL

功能适配度（权重25%）

0/5

安全及权限边界（权重20%）

0/5

运行稳定性（权重15%）

0/5

资源消耗（权重15%）

0/5

可维护及扩展性（权重10%）

0/5

集成复杂度（权重10%）

0/5

许可证及长期风险（权重5%）

0/5

全部适用的安全、授权及硬性技术要求已实际通过

综合评分

# **0.0****/100**

硬性要求未确认，不得正式采用

复制技术评审结果候选评分权重及决策阈值，正式评分必须依据实际PoC证据。

# **第二十二章：PoC成本控制**

建议采用先零成本、后小额授权验证的方式。

PoC候选总预算

# **¥****300**



¥0

¥500

¥1000

模型网关及真实API验证

¥45.00

多Agent自主协作

¥75.00

RD-Agent研究验证

¥75.00

独立审计模型验证

¥45.00

完整研发闭环

¥30.00

异常及费用储备

¥30.00

预算规划示例，尚未授权实际支出。不包含电费、硬件升级或付费行情采购。

初期环境、数据库、任务状态机、事件总线、确定性回测、沙箱及模拟模型测试均可优先采用零API费用方案。

真实模型测试单独审批，未经批准默认付费预算为零。

# **第二十三章：PoC实施阶段及时间规划**

建议采用20个工作日作为初步规划，而不是一次性让Codex完成所有24项任务。

候选实施周期 · 20个工作日

S0 环境及工程初始化

2天

S1 数据库及事件

3天

S2 记忆及Agent框架

3天

S3 开源量化组件

3天

S4 数据、回测及评价

3天

S5 审计、回放及安全

3天

S6 完整闭环及技术决策

3天

第1天第10天第20天

时间为工程规划估算，不是实际工期承诺。遇到依赖、安全或数据问题应调整周期，不降低验收要求。

# **第二十四章：可交给Codex的完整任务清单**

以下任务按照实际依赖关系执行。

## **PoC执行任务表**

## **0****/24**

S0 基础环境

0/2

POC-01 环境及资源核查

POC-02 新工程初始化

S1 数据库及事件

0/2

POC-03 MySQL事务

POC-04 Redis及Outbox

S2 智能运行及记忆

0/6

POC-05 Milvus

POC-06 Neo4j

POC-07 混合记忆

POC-08 LangGraph

POC-09 LiteLLM

POC-10 十Agent协作

S3 开源组件

0/4

POC-11 RD-Agent

POC-12 AgentQuant

POC-13 QuantMind

POC-14 Qlib及vn.py

S4 量化研究

0/3

POC-15 历史数据中心

POC-16 双回测引擎

POC-17 确定性评价

S5 安全及科学验证

0/6

POC-18 独立审计

POC-19 历史行情回放

POC-20 四级预算

POC-21 任务恢复

POC-22 沙箱及安全

POC-23 自主进化

S6 系统集成

0/1

POC-24 完整自主研发闭环

复制全部PoC任务清单当前尚无新工程实际测试结果，只有取得真实验收证据后才应勾选。

# **第二十五章：PoC最终交付物**

正式完成全部PoC后，需要形成以下工程资料。

```
docs/
├── POC_PLAN_V2.0.md
├── POC_FINAL_REPORT.md
├── POC_ACCEPTANCE_MATRIX.md
├── POC_RESOURCE_REPORT.md
├── POC_SECURITY_REPORT.md
├── POC_COST_REPORT.md
├── TECH_STACK_FINAL.md
│
├── adr/
│   ├── ADR-001-DATABASE.md
│   ├── ADR-002-MEMORY.md
│   ├── ADR-003-AGENT-RUNTIME.md
│   ├── ADR-004-MODEL-GATEWAY.md
│   ├── ADR-005-RESEARCH-ENGINE.md
│   ├── ADR-006-BACKTEST.md
│   ├── ADR-007-EVENT-BUS.md
│   └── ADR-008-SANDBOX.md
│
└── poc-reports/
    ├── POC-01-REPORT.md
    ├── POC-02-REPORT.md
    ├── ...
    └── POC-24-REPORT.md
```

此外必须保留可执行测试代码、依赖锁文件、Docker配置、测试日志、JUnit结果、基准数据及可复现命令。

# **第二十六章：正式工程开发准入标准**

PoC完成后，满足以下条件才能进入完整SDD及正式工程开发。

| 验收领域     | 强制要求                       |
| ------------ | ------------------------------ |
| 基础环境     | 可重复部署                     |
| 数据库       | 事务及并发控制通过             |
| Agent运行    | 持久化、按需唤醒及权限控制通过 |
| 模型网关     | 预算、计量及密钥保护通过       |
| 数据中心     | PIT、快照及质量控制通过        |
| 量化回测     | 基准结果可复现                 |
| 独立评价     | 指标独立计算通过               |
| 独立审计     | 否决及盲测隔离通过             |
| 历史回放     | 撮合及账户对账通过             |
| 预算控制     | 不存在并发超预算               |
| 任务恢复     | 不存在重复业务副作用           |
| 沙箱安全     | 已定义隔离测试通过             |
| 自主进化     | 版本、审批及回退通过           |
| 完整研发闭环 | 成功及失败路径均可执行         |
| 产品边界     | 不存在真实交易通路             |

最终技术选型不能仅依据综合评分，必须同时满足适用的硬性安全及业务要求。

# **第二十七章：现在交给Codex的第一项任务**

不建议把全部24项任务一次性发送给Codex执行。

当前先完成S0阶段，也就是全新工程环境核查及初始化准备。

以下内容可以直接复制给Codex。

# AI Quant Super Agent

## S0 — 全新工程初始化及技术PoC环境准备

### 一、项目背景

本项目正式采用全新独立工程开发模式。

旧AgentQuant工作台及相关业务代码不再作为新工程依赖，不需要迁移、修复或重构。

保留已有Docker镜像及基础设施，优先复用经过核验的兼容镜像，但不得直接复用其他项目的业务数据库及数据卷。

### 二、产品及架构基线

- PRD V1.1。
- SAD V1.2。
- 高保真HTML原型V2.0及历史回放修订。
- 技术PoC验证方案V2.0。
- 十个Agent及十大核心功能中心。
- 统一公共群聊及全局动态数据流向。
- V1优先自主量化研发及历史行情回放。
- 策略验证路径为G1～G6、G7-A、R研究级准入。
- 实时模拟G7-B及正式准入G8延期。
- 严格禁止真实资金交易。

### 三、候选技术栈

后端：Python 3.11、FastAPI、Pydantic、SQLAlchemy、Alembic。

前端：React、TypeScript、Vite、ECharts、React Flow。

数据库：MySQL 8.4、Redis 7、Milvus 2.5.10、Neo4j 5.26。

数据计算：Parquet、DuckDB、Polars、NumPy、SciPy。

Agent及模型：LangGraph、LiteLLM候选。

部署：Windows、WSL2、Docker Compose。

所有候选组件最终采用条件以实际PoC结果为准。

### 四、当前硬件

- AMD Ryzen 5 4600U。
- 6核12线程。
- 16GB级物理内存。
- Docker可用内存此前约7.44GiB。
- D盘此前剩余约65.5GiB。

执行前重新核查当前资源。

### 五、POC-01任务

1. 检查Windows、WSL2及Docker版本。
2. 检查Python、Git、Node.js及uv可用性。
3. 检查当前Docker Context及Compose版本。
4. 检查已有MySQL、Redis、Milvus、Neo4j及PostgreSQL镜像版本。
5. 检查Docker磁盘占用及可用空间。
6. 检查候选端口冲突。
7. 核查WSL2 Linux工作区及Windows目录的文件访问情况。
8. 提出适合当前硬件的轻量PoC部署配置。
9. 明确新工程目录、数据目录及Docker独立命名空间。

### 六、POC-02任务

先确认新工程目录为空且不属于旧项目。

创建全新独立工程，初始化Git仓库、Python虚拟环境及依赖管理。

创建基础目录：

- docs/
- infrastructure/
- poc/
- adapters/
- tests/
- fixtures/
- scripts/
- artifacts/
- prototypes/

创建AGENTS.md、README.md、pyproject.toml、依赖锁文件、.gitignore及.env.example。

仅安装必要的基础开发及测试依赖。

创建一个最小Python测试及一个环境检查测试，实际运行并记录结果。

编制独立Docker Compose候选配置，但本阶段暂不启动数据库。

### 七、强制约束

- 不修改旧AgentQuant工程。
- 不删除旧代码。
- 不清理Docker镜像、容器、网络及数据卷。
- 不连接其他项目业务数据库。
- 不启动全部数据库服务。
- 不擅自安装大型依赖。
- 不下载大规模行情数据。
- 不调用付费模型API。
- 不输出任何真实密钥及密码。
- 不部署真实交易接口。
- 不擅自修改系统级WSL2及Docker资源配置。
- 遇到环境缺失或依赖冲突时，先记录问题及建议。

### 八、交付文件

在新工程docs/poc-reports/目录生成：

1. POC-01-ENVIRONMENT-REPORT.md
2. POC-02-BOOTSTRAP-REPORT.md
3. POC-INFRASTRUCTURE-INVENTORY.md
4. POC-RESOURCE-PLAN.md
5. POC-EXECUTION-LOG.md

所有测试结果必须包含实际命令、退出码、环境版本及证据。

未执行项目必须标记为NOT_RUN。

### 九、结束条件

完成S0阶段后停止。

不得自动进入S1数据库测试、模型接入或业务功能开发。

等待人工及架构评审确认。

# **第二十八章：当前项目总体进度**

# **AI QUANT SUPER AGENT**

GREENFIELD PROJECT STATUS

六项核心产品需求

已确认

十大核心功能中心

已设计

高保真HTML原型

V2.0待同步修订

产品需求PRD

V1.1

系统架构SAD

V1.2候选技术待验证

全新工程开发路线

已确认

技术PoC方案

V2.0本次编制

S0环境及初始化

下一步执行

24项技术PoC

尚未实际执行

系统详细设计SDD

待编制

完整工程开发资料包

待生成

正式软件开发

尚未开始

方案章节

# **28**

专项PoC

# **24**

实施阶段

# **7**

专业Agent

# **10**

核心功能中心

# **10**

已执行PoC

# **0**

本次完成的是全新工程技术PoC验证方案V2.0。技术阈值、测试规模、预算及工期属于建议配置，尚未经过实际环境验证。本轮没有访问你的电脑、安装依赖、启动容器、创建新工程或生成独立下载版工程文档。

**下一步先让Codex执行S0任务。**

等S0环境报告通过评审后，再开始MySQL事务、Redis事件总线及混合长期记忆验证。此后按照技术PoC结果确定最终技术栈，编制完整SDD及工程开发资料包，再正式建设整个AI量化研发系统。