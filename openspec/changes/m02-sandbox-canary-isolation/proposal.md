## Why

现有固定沙箱证据包含配置、授权工件与停机，但尚无明确存在、可用的文件及数据库端点作为拒绝访问的正对照。补 POC-22 §17.1 / AT12 的限定实机证据。

## What Changes

- 增加一个固定验收探针，以只含合成文件及临时 Redis 的隔离对照环境验证可达和拒绝两种条件。
- 禁止用户传入镜像、文件路径、命令或目的地；不开放任何执行 API。

## Capabilities

### New Capabilities

- `sandbox-canary-isolation`：成对验证合成敏感文件及测试数据库端点在沙箱中不可访问。

### Modified Capabilities

无。

## Impact

仅项目局部测试、固定 Docker 探针及证据。无业务数据库访问、真实密钥、卷变更或受保护服务接线；不代替 AT12 或 M02-V。
