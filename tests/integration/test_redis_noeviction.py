from __future__ import annotations

import subprocess
import time
from uuid import uuid4


REDIS_IMAGE = (
    "docker.io/library/redis@sha256:"
    "7f7d30b7fdd09467bac58198a1f166dd69789d348d4fe859cccb20e0cf287fbe"
)


def _run(args, **kwargs):
    return subprocess.run(args, check=True, capture_output=True, timeout=60, **kwargs)


def test_redis_noeviction_rejects_write_at_memory_limit_without_losing_keys():
    """Use a tiny isolated throwaway Redis; never pressure the persistent service."""
    name = f"aqs-poc-redis-pressure-{uuid4().hex[:10]}"
    started = False
    try:
        _run(["docker", "run", "-d", "--name", name, "--network", "none",
              "--memory", "32m", "--cpus", "0.25", "--pids-limit", "64",
              REDIS_IMAGE, "redis-server", "--save", "", "--appendonly", "no",
              "--maxmemory", "8mb", "--maxmemory-policy", "noeviction"])
        started = True
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            probe = subprocess.run(["docker", "exec", name, "redis-cli", "ping"],
                                   capture_output=True, timeout=5)
            if probe.returncode == 0 and probe.stdout.strip() == b"PONG":
                break
            time.sleep(0.25)
        else:
            raise AssertionError("isolated pressure Redis failed to start")

        def resp(parts):
            out=[f"*{len(parts)}\r\n".encode()]
            for part in parts:
                value=part if isinstance(part,bytes) else str(part).encode()
                out.extend((f"${len(value)}\r\n".encode(),value,b"\r\n"))
            return b"".join(out)

        # Use separate Redis commands (not Lua: scripts defer maxmemory checks until
        # completion) so the server can reject writes as soon as the cap is reached.
        commands=[resp(["SET","sentinel","preserved"])]
        commands.extend(resp(["SET",f"fill:{i}",b"x"*16384]) for i in range(2000))
        piped=subprocess.run(["docker","exec","-i",name,"redis-cli","--pipe"],
                             input=b"".join(commands),capture_output=True,timeout=90)
        summary=piped.stdout.decode(errors="replace")
        assert "errors: 0" not in summary, "memory pressure did not trigger rejected writes"
        assert piped.returncode in (0,1) and b"OOM command not allowed" in piped.stderr, f"expected Redis OOM rejection: {summary}"
        failed_writes=int(summary.split("errors:",1)[1].split(",",1)[0].strip())
        assert failed_writes>0, f"memory pressure did not cause a rejected write: {summary}"
        sentinel=_run(["docker","exec",name,"redis-cli","--raw","GET","sentinel"]).stdout.decode().strip()
        assert sentinel=="preserved", "an existing key was evicted despite noeviction"
        count=int(_run(["docker","exec",name,"redis-cli","--raw","DBSIZE"]).stdout.decode().strip())
        assert 1<count<2001, f"expected partial writes before OOM rejection, got {count} keys"

        policy = _run(["docker", "exec", name, "redis-cli", "--raw", "CONFIG", "GET", "maxmemory-policy"]).stdout.decode().splitlines()
        assert policy == ["maxmemory-policy", "noeviction"]
    finally:
        if started:
            subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=30)
