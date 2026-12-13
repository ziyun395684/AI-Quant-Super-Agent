import json

import pytest

from scripts.dev_controller import QueueError, flatten, plan


def queue():
    return {
        "schema_version": 1,
        "execution_mode": "safe-planner",
        "policy": {"max_tasks_per_batch": 2},
        "batches": [
            {"id": "B1", "name": "batch", "tasks": [
                {"id": "A", "status": "ready", "depends_on": [], "priority": 10},
                {"id": "B", "status": "queued", "depends_on": ["A"], "priority": 9},
                {"id": "C", "status": "queued", "depends_on": ["B"], "priority": 8},
            ]}
        ],
    }


def test_planner_selects_dependency_order_and_respects_batch_limit():
    selected = plan(queue())
    assert [task["id"] for task in selected] == ["A", "B"]


def test_completed_dependencies_are_satisfied():
    data = queue()
    data["batches"][0]["tasks"][0]["status"] = "done"
    assert [task["id"] for task in plan(data)] == ["B", "C"]


def test_blocked_task_is_not_selected():
    data = queue()
    data["batches"][0]["tasks"][0]["status"] = "blocked"
    assert plan(data) == []


def test_unknown_dependency_is_rejected():
    data = queue()
    data["batches"][0]["tasks"][1]["depends_on"] = ["MISSING"]
    with pytest.raises(QueueError, match="unknown dependencies"):
        flatten(data)


def test_dependency_cycle_is_rejected():
    data = queue()
    data["batches"][0]["tasks"][0]["depends_on"] = ["C"]
    with pytest.raises(QueueError, match="cycle"):
        flatten(data)


def test_duplicate_task_id_is_rejected():
    data = queue()
    data["batches"][0]["tasks"].append(
        {"id": "A", "status": "queued", "depends_on": []}
    )
    with pytest.raises(QueueError, match="duplicate"):
        flatten(data)


def test_done_tasks_are_not_scheduled():
    data = queue()
    for task in data["batches"][0]["tasks"]:
        task["status"] = "done"
    assert plan(data) == []
