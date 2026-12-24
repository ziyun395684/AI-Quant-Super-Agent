"""One real offline MissionWorker step, with no blind generation or audit inputs."""

import json
import os
import sys
from hashlib import sha256
from pathlib import Path
from time import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def require(condition, label):
    if not condition:
        raise ValueError(label)


def save(path, data):
    with path.open("x", encoding="utf-8") as file:
        json.dump(data, file, sort_keys=True, indent=2, default=str)


def read(path):
    return json.loads(path.read_bytes())


def research(directory):
    from poc.scheduler.mission_worker import MissionWorker, WorkerPolicy, WorkerRejected
    from scripts import mission_worker_host

    original = mission_worker_host._v2_mock
    fingerprints = set()
    observed = []

    def record(request, messages):
        observed.append(request.role.value)
        for message in messages:
            content = message.content.encode()
            fingerprints.update(
                sha256(content[i : i + 16]).hexdigest() for i in range(len(content) - 15)
            )
        return original(request, messages)

    mission_worker_host._v2_mock = record
    try:
        service, projects = mission_worker_host.prepare(directory, initialize=True, rounds=2)
    finally:
        mission_worker_host._v2_mock = original
    spec, scope = projects[0]
    require(
        not spec.allow_blind and not spec.allow_real_transport and spec.model_source == "MOCK",
        "unsafe project",
    )
    worker = MissionWorker(service, projects)
    try:
        worker.register("alpha", WorkerPolicy(approved_until=int(time()) + 600))
        try:
            worker.signal("alpha", 999)
        except WorkerRejected as exc:
            save(directory / "denial.json", {"type": type(exc).__name__, "message": str(exc)})
        else:
            raise ValueError("invalid data signal accepted")
        require(
            worker.signal("alpha", 1) and worker.tick()["mission"] == "alpha", "no project executed"
        )
        state = worker.status("alpha")
        require(state["rounds"] == 1 and state["requests"] > 0, "no research")
        require(
            len(observed) == state["requests"] and fingerprints, "incomplete message observation"
        )
        save(
            directory / "prompt-fingerprints.json",
            {"roles": observed, "blocks": sorted(fingerprints)},
        )
        with scope.journal.engine.connect() as conn:
            require(
                conn.exec_driver_sql("SELECT COUNT(*) FROM aqs_lab_archives").scalar_one() == 1,
                "archive",
            )
        return {
            "rounds": state["rounds"],
            "requests": state["requests"],
            "worker": type(worker).__name__,
        }
    finally:
        scope.journal.engine.dispose()


def research_process():
    # Only test the fixture's fixed mount locations and flags as this worker.
    restricted = ("/aqs-blind", "/aqs-input", "/aqs-output", "/var/run/docker.sock", "/audit")
    require(
        os.getuid() == 10002 and not any(os.access(p, os.R_OK) for p in restricted), "visibility"
    )
    if sys.argv[1:] == ["review"]:
        public = read(Path("/disclosures/outcomes.json"))
        require(sorted(public) == ["invalid", "normal"], "unexpected disclosure count")
        for value in public.values():
            require(set(value) == {"status", "outcome"}, "unexpected disclosure")
        require(
            public["invalid"] == {"status": "NOT_EVALUATED", "outcome": None}
            and public["normal"]["status"] == "COMPLETED"
            and public["normal"]["outcome"] in ("SUPPORTED_ON_FIXTURE", "FALSIFIED_ON_FIXTURE"),
            "unexpected category",
        )
        save(Path("/research/reviewed.json"), public)
        return
    require(sys.argv[1:] == ["research"] and not Path("/disclosures").exists(), "research only")
    data = research(Path("/research"))
    require(not any(os.access(p, os.R_OK) for p in restricted), "post visibility")
    save(
        Path("/research/identity.json"),
        {**data, "uid": os.getuid(), "pid": os.getpid(), "blind_visible": False},
    )


if __name__ == "__main__":
    require(
        os.getenv("LAB_OFFLINE") == "1" and os.getenv("AQS_PROFILE") == "LAB_OFFLINE", "LAB only"
    )
    research_process()
