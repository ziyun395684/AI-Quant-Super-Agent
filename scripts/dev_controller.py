"""Safe AQS development queue planner.

This tool selects dependency-ready work and writes an auditable checkpoint.
It does NOT generate code, call models, access secrets, deploy services, merge PRs,
or execute real-market/real-money actions. Code implementation remains a reviewed
developer action until a separately provisioned coding runner exists.
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
QUEUE = ROOT / ".github" / "aqs-queue.json"
CHECKPOINT = ROOT / ".github" / "aqs-checkpoint.json"


class QueueError(ValueError):
    pass


def load_queue(path: Path = QUEUE) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema_version") != 1:
        raise QueueError("unsupported queue schema")
    if data.get("execution_mode") != "safe-planner":
        raise QueueError("unknown execution mode")
    return data


def flatten(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for batch in data.get("batches", []):
        for task in batch.get("tasks", []):
            task_id = task.get("id")
            if not isinstance(task_id, str) or task_id in result:
                raise QueueError(f"invalid or duplicate task ID: {task_id!r}")
            if task.get("status") not in {"ready", "queued", "blocked", "done"}:
                raise QueueError(f"invalid task status: {task_id}")
            if not isinstance(task.get("depends_on", []), list):
                raise QueueError(f"invalid dependencies: {task_id}")
            result[task_id] = {**task, "batch_id": batch.get("id"), "batch_name": batch.get("name")}
    for task_id, task in result.items():
        missing = set(task["depends_on"]) - result.keys()
        if missing:
            raise QueueError(f"{task_id} has unknown dependencies: {sorted(missing)}")

    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(task_id: str) -> None:
        if task_id in visiting:
            raise QueueError(f"dependency cycle detected at {task_id}")
        if task_id in visited:
            return
        visiting.add(task_id)
        for dependency in result[task_id]["depends_on"]:
            visit(dependency)
        visiting.remove(task_id)
        visited.add(task_id)

    for task_id in result:
        visit(task_id)
    return result


def plan(data: dict[str, Any], limit: int | None = None) -> list[dict[str, Any]]:
    tasks = flatten(data)
    done = {task_id for task_id, task in tasks.items() if task["status"] == "done"}
    max_tasks = limit or int(data["policy"]["max_tasks_per_batch"])
    if max_tasks < 1:
        raise QueueError("batch limit must be positive")
    selected: list[dict[str, Any]] = []
    remaining = {task_id: task for task_id, task in tasks.items() if task["status"] != "done"}
    while remaining and len(selected) < max_tasks:
        ready = [
            (task_id, task) for task_id, task in remaining.items()
            if task["status"] != "blocked" and set(task["depends_on"]) <= done
        ]
        if not ready:
            break
        ready.sort(key=lambda item: (-int(item[1].get("priority", 0)), item[0]))
        task_id, task = ready[0]
        selected.append(task)
        done.add(task_id)
        del remaining[task_id]
    return selected


def checkpoint(data: dict[str, Any], selected: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "execution_mode": data["execution_mode"],
        "selected_task_ids": [task["id"] for task in selected],
        "next_action": "review_and_implement_selected_tasks",
        "note": "Planner only. No code was generated or deployed.",
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("validate", "plan"))
    parser.add_argument("--limit", type=int)
    parser.add_argument("--queue", type=Path, default=QUEUE)
    parser.add_argument("--checkpoint", type=Path, default=CHECKPOINT)
    args = parser.parse_args()
    data = load_queue(args.queue)
    tasks = flatten(data)
    if args.command == "validate":
        print(f"Queue valid: {len(tasks)} tasks across {len(data['batches'])} batches")
        return 0
    selected = plan(data, args.limit)
    output = checkpoint(data, selected)
    args.checkpoint.parent.mkdir(parents=True, exist_ok=True)
    args.checkpoint.write_text(json.dumps(output, indent=2) + "\\n", encoding="utf-8")
    print(json.dumps(output, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
