from __future__ import annotations

import ctypes
import json
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from sqlalchemy import text

from .conftest import REPORT_DIR, accounts

class MEMORYSTATUSEX(ctypes.Structure):
    _fields_=[("dwLength",ctypes.c_ulong),("dwMemoryLoad",ctypes.c_ulong),("ullTotalPhys",ctypes.c_ulonglong),("ullAvailPhys",ctypes.c_ulonglong),("ullTotalPageFile",ctypes.c_ulonglong),("ullAvailPageFile",ctypes.c_ulonglong),("ullTotalVirtual",ctypes.c_ulonglong),("ullAvailVirtual",ctypes.c_ulonglong),("ullAvailExtendedVirtual",ctypes.c_ulonglong)]

def host_available_mib():
    state=MEMORYSTATUSEX(); state.dwLength=ctypes.sizeof(state)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(state)):
        raise OSError("GlobalMemoryStatusEx failed")
    return int(state.ullAvailPhys/(1024*1024))

def docker_stats():
    p=subprocess.run(["docker","stats","--no-stream","--format","{{.Name}}|{{.MemUsage}}|{{.CPUPerc}}"],capture_output=True,text=True,timeout=15)
    if p.returncode: return {"error":"docker stats failed"}
    return {line.split("|",1)[0]:line.split("|",1)[1] for line in p.stdout.splitlines()}

def test_db14_resource_usage_and_guarded_pressure(engine, unique_prefix):
    REPORT_DIR.mkdir(parents=True,exist_ok=True)
    samples=[]
    def sample():
        m=host_available_mib(); samples.append({"available_host_mib":m,"docker":docker_stats()})
        return m
    initial=sample()
    if initial<1024:
        (REPORT_DIR/f"resource-{unique_prefix}.json").write_text(json.dumps({"status":"PAUSED_BELOW_1GIB","samples":samples},indent=2),encoding="utf-8")
        pytest.skip("pressure test paused: host available memory below 1 GiB")
    # Conservative load only. Start at four workers; grow to eight only with >=3 GiB free.
    workers=[4]
    if initial>=3072: workers.append(8)
    key=f"pressure-{unique_prefix}"
    with engine.begin() as c: c.execute(accounts.insert().values(account_id=key,balance=0,version=0))
    completed=0; paused=False
    for count in workers:
        def update(i):
            with engine.begin() as c:
                c.execute(accounts.update().where(accounts.c.account_id==key).values(balance=accounts.c.balance+1,version=accounts.c.version+1))
        with ThreadPoolExecutor(max_workers=count) as pool:
            futures=[]
            for i in range(100):
                if sample()<1024:
                    paused=True; break
                futures.append(pool.submit(update,i))
            for f in futures:
                f.result(); completed+=1
                if sample()<1024:
                    paused=True; break
        if paused: break
    row=engine.connect().execute(accounts.select().where(accounts.c.account_id==key)).one()
    assert row.balance==completed and row.version==completed
    (REPORT_DIR/f"resource-{unique_prefix}.json").write_text(json.dumps({"status":"PAUSED_BELOW_1GIB" if paused else "COMPLETED","workers_used":workers,"operations":completed,"samples":samples},indent=2),encoding="utf-8")
    assert not paused, "host available memory fell below 1 GiB; pressure load paused"
