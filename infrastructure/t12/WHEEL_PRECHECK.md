# T12 正式 Linux 依赖预检

从代码根目录使用项目既有 p311 环境运行。无需网络、Docker、API Key 或安装权限。

```powershell
python -I -B scripts/t12_wheel_precheck.py
python -I -B scripts/t12_wheel_precheck.py --lock-sha256 $ReviewedLockSha256
```

第一条仅盘点，未提供独立清单摘要时必定阻断。第二条要求由独立审核来源提供清单文件的 SHA-256 摘要，格式为 64 个小写十六进制字符。不要根据待检查的包或同处的清单临时生成信任依据。摘要验证只检查输入一致性，来源身份须由操作者在独立渠道核实。

## 准备受审材料

- 从已审批的离线介质取得包及清单。每个 `requirements.txt` 精确版本只放一个目标 wheel 到 `infrastructure/t12/wheels/`，不要放子目录、其他版本、压缩源码包或说明文件。保留原始文件名。只允许常规文件，不接受符号链接、重解析点或多重硬链接。不要把包纳入 Git。
- 将由审核方提供的原始 UTF-8 JSON 保存为 `infrastructure/t12/wheel-lock.json`。摘要覆盖文件全部字节，包括换行。勿修改格式。锁定清单与安装包分开存放，构建模板不把清单复制进镜像。
- 清单仅含下表字段，不允许重复字段。基础镜像对应的 glibc 和 Python 版本由审核方从固定 Linux 镜像核实。不可填写 Windows 工作站版本或将本机实验镜像作为正式来源。

| 字段 | 值 |
| --- | --- |
| `schema` | `T12.Wheels.1` |
| `base` | `python:3.11-slim@sha256:7032841967d07aa3353905945dc186901c89b6b319c61425f4439f677a4a8a34` |
| `platform` | `linux/amd64` |
| `python` | 对应 CPython 3.11 的完整三段版本字符串 |
| `glibc` | 对应 glibc 的两段版本字符串，主版本为 2 |
| `wheels` | JSON 对象，键为完整 wheel 文件名，值为审核方确认的原始包 SHA-256 小写十六进制字符串 |

## 解读

退出 0 表示依赖收据与当前目标、文件集合及包元数据匹配。退出 2 表示阻断，标准输出中的 JSON 列出 `issues` 和 `missing`。不回显未核实的文件名或文件内容。脚本不下载、安装、解压至磁盘、导入或执行包内代码。

每次变更基础镜像、清单、要求文件、目录内容或制品后均须重新核验。构建前保持这些输入不可变。预检通过只针对当前读取的文件，不能替代正式镜像内的离线安装、`pip check`、运行验证、来源审核、账号隔离或真实调用授权。正式构建与启动仍需由项目负责人按相应授权和门槛执行。

## 构建时再次核验

受控构建方须在断网、已缓存固定基础镜像的本机环境中使用 BuildKit。先检查内存、Docker 上下文和构建输入。独立取得的公开清单通过 BuildKit 临时只读挂载提供，`T12_LOCK_SHA256` 只传审核方核准的公开摘要。不得传 API Key、身份材料或业务文件。以下是条件具备后的命令，本轮未构建正式镜像。

```powershell
& $py -I -B scripts/t12_wheel_precheck.py --lock-sha256 $ReviewedLockSha256
if ($LASTEXITCODE -ne 0) { throw '缺少受审材料或预检失败' }
docker build --pull=false --network=none --no-cache --secret id=t12_lock,src=infrastructure/t12/wheel-lock.json --build-arg "T12_LOCK_SHA256=$ReviewedLockSha256" -f infrastructure/t12/Dockerfile -t aqs-t12-host:review .
```

构建步骤用标准库复核摘要、目标 Python、架构、glibc、包集合、版本和每包哈希，再由 pip 按 `--require-hashes` 离线安装并核对依赖，最后以运行身份检查宿主入口和账号交接库可导入。任一步不通过即停止。清单和依赖目录被 Git 忽略。镜像只有经过独立运行核验并登记内容摘要后才可用于受控宿主。
