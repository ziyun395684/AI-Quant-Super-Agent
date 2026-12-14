# S1-01 runtime blocker evidence — 2026-12-12

All commands were run from `D:\quantity\ownerquanty\AI-Quant-Super-Agent\aqs-poc` in Windows PowerShell unless noted. No passwords or environment secrets are included.

| Actual command/action | Exit/result | Evidence |
|---|---:|---|
| `Get-CimInstance Win32_OperatingSystem` | 0 | Available physical memory observed between 2,527 and 3,482 MiB during checks; latest captured 3,317 MiB. The revised 2 GiB launch minimum was met; >=3 GiB remains a recommendation. |
| `Get-PSDrive D` | 0 | 63.04 GiB free at latest check. |
| `docker context show` | 0 | `desktop-linux`. |
| `Get-NetTCPConnection -State Listen -LocalPort 13306` | 0 | No listening socket. |
| `Test-NetConnection 127.0.0.1 -Port 13306 -InformationLevel Quiet` | false | Host loopback endpoint is not reachable. |
| `docker inspect aqs-poc-mysql --format '...{{json .HostConfig.PortBindings}}...{{json .NetworkSettings.Ports}}...'` | 0 | HostConfig requests 127.0.0.1:13306; runtime ports are `{"3306/tcp":[]}`. |
| `docker ps --filter name=aqs-poc-mysql --format '{{.Names}} {{.Status}} {{.Ports}}'` | 0 | Container healthy; displayed ports only `3306/tcp`, no host mapping. |
| `docker network inspect aqs-poc-network --format '...Internal={{.Internal}}...'` | 0 | Dedicated network reports `Internal=true`; its MySQL address is 172.31.0.2. |
| `Test-NetConnection 172.31.0.2 -Port 3306 -InformationLevel Quiet` | true (TCP probe only) | TCP probe alone did not establish MySQL protocol connectivity. A subsequent credentialed SQLAlchemy/PyMySQL `SELECT VERSION()` attempt via `172.31.0.2:3306` exited 1 with WinError 10054 / connection reset. It was not a usable host endpoint and was not substituted. |
| `conda run --no-capture-output -n p311 python -m pytest tests/integration --collect-only -q` | 1 | Import-time connection to 127.0.0.1:13306 failed with WinError 10061. Failure preceded DDL and test collection. |
| `docker stop --time 20 aqs-poc-mysql` then `docker start aqs-poc-mysql` | 0 / 0 | Authorized PoC-only stop/start; returned healthy, but port still not published. |
| `docker compose -p aqs-poc -f infrastructure/compose.poc.yaml up -d --no-deps --pull never --force-recreate mysql` | 0 | Recreated only the PoC MySQL container, reusing `aqs-poc-mysql-data`; no image pull and no volume deletion. Mapping remained absent. |
| `docker compose -p aqs-poc -f infrastructure/compose.poc.yaml config --quiet` | 0 | Compose syntax/config validates; this does not prove runtime port publication. |
| `docker stats --no-stream --format '{{.Name}} {{.MemUsage}} {{.CPUPerc}}'` | 0 | PoC MySQL ~451.6 MiB / 1.172 GiB limit; old containers only observed, not changed. |

## Stop decision

The resource gate passed. S1-01 database cases did not run because the approved 127.0.0.1:13306 endpoint was unavailable at runtime. Changing to the reachable Docker-internal IP or changing the network's external-isolation property requires human/architecture confirmation. No DB-01–DB-14 result is claimed.
Additional safe connectivity probe (no test DDL):

| Actual command/action | Exit/result | Evidence |
|---|---:|---|
| `conda run --no-capture-output -n p311 python -c "...SQLAlchemy/PyMySQL SELECT VERSION() via 172.31.0.2:3306..."` | 1 | TCP-only probe had misleadingly returned true; actual MySQL handshake/query reset with WinError 10054. No SQL test suite ran. Secret was read locally from `.secrets/`; it was not printed or persisted in this report. |
| `Get-NetRoute -DestinationPrefix '172.31.0.0/16'` / `route print 172.31.0.0` | no route returned | Windows has no route entry for the Docker internal subnet. |

Thus neither the approved loopback publication nor the direct container-IP path is usable from `p311` in the current Docker Desktop network arrangement. Do not treat the earlier TCP probe as successful MySQL connectivity.