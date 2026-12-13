---
name: docker-operations
description: 当创建、启动、检查、调试或停止本项目Docker容器、网络、数据卷及Compose服务时使用。
---

# Docker operations workflow

## Scope
Operate only this repository's explicitly named PoC resources. Current approved local-PoC boundaries are in `AGENTS.md`; they do not define production isolation.

## Steps
1. Inspect Docker context, daemon, Compose version, port listeners, resource availability, exact container/network/volume names, and current project status before changing anything.
2. Use Windows PowerShell for Docker Desktop operations in this project. Do not assume WSL CLI can reach Docker Desktop unless verified.
3. Prefer pinned image tags plus digest. Record source, platform, digest, size, and known scan status. Do not claim an image is vulnerability-free when scanning was not completed.
4. Bind development services to `127.0.0.1` only unless the approved architecture explicitly says otherwise.
5. Apply CPU, memory, PID, log, healthcheck, restart, and persistence limits. Keep secrets in ignored ACL-restricted files or approved secret injection; never print them.
6. Preserve named volumes. Never use `down -v`, `docker system prune`, `docker volume prune`, or broad cleanup commands.
7. Verify runtime state with `docker inspect`, `docker port`, health status, real protocol-level client checks, and resource statistics. Compose `config` success alone is not runtime proof.
8. For rollback, stop only the named project service and restore the saved project config; preserve volumes and unrelated containers.

## Acceptance
Actual service protocol check passes, only intended loopback ports are published, resource limits are effective, data persists across restart, and unrelated Docker resources are unchanged.
