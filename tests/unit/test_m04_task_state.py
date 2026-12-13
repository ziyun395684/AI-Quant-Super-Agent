import pytest

from poc.scheduler.task_state import LeaseRef, Task, TaskState, TransitionDenied

CHECKPOINT = "a" * 64
RESULT = "b" * 64


def ready(*, cap=2, task_id="task-1") -> Task:
    return Task.new(task_id, max_attempts=cap, lease_duration=5, retry_delay=3, now=10)


def claim(task: Task, *, worker="worker-a", now=10) -> Task:
    return task.claim(worker, revision=task.revision, now=now)


def test_expiry_at_deadline_preserves_checkpoint_and_fences_old_worker():
    running = claim(ready())
    old = running.lease
    assert old is not None
    saved = running.write_checkpoint(old, CHECKPOINT, revision=running.revision, now=13)
    with pytest.raises(TransitionDenied, match="has not expired"):
        saved.expire(revision=saved.revision, now=14)
    with pytest.raises(TransitionDenied, match="expired"):
        saved.succeed(old, RESULT, revision=saved.revision, now=15)
    wait = saved.expire(revision=saved.revision, now=15)
    assert wait.state is TaskState.RETRY_WAIT and wait.ready_at == 18
    with pytest.raises(TransitionDenied, match="not eligible"):
        claim(wait, now=17)
    running = claim(wait, now=18)
    assert running.checkpoint == CHECKPOINT
    assert running.lease == LeaseRef("task-1", "worker-a", 2)
    with pytest.raises(TransitionDenied, match="wrong"):
        running.succeed(old, RESULT, revision=running.revision, now=18)
    finished = running.succeed(running.lease, RESULT, revision=running.revision, now=18)
    assert (finished.state, finished.result, finished.lease) == (TaskState.SUCCEEDED, RESULT, None)
    with pytest.raises(TransitionDenied):
        claim(finished, now=18)


def test_heartbeat_requires_live_lease_and_extends_deadline():
    running = claim(ready())
    assert running.lease is not None
    live = running.heartbeat(running.lease, revision=running.revision, now=14)
    assert live.expires_at == 19
    with pytest.raises(TransitionDenied, match="expired"):
        live.heartbeat(running.lease, revision=live.revision, now=19)
    assert live.succeed(running.lease, RESULT, revision=live.revision, now=18).result == RESULT


def test_pause_revokes_existing_lease_and_resume_does_not_complete():
    running = claim(ready())
    assert running.lease is not None
    saved = running.write_checkpoint(running.lease, CHECKPOINT, revision=1, now=11)
    paused = saved.pause(revision=saved.revision, now=12)
    assert paused.state is TaskState.PAUSED and paused.lease is None
    with pytest.raises(TransitionDenied, match="wrong"):
        paused.succeed(running.lease, RESULT, revision=paused.revision, now=12)
    resumed = paused.resume(revision=paused.revision, now=13)
    assert (resumed.state, resumed.attempts, resumed.checkpoint, resumed.result) == (
        TaskState.READY,
        1,
        CHECKPOINT,
        None,
    )
    cancelled = resumed.cancel(revision=resumed.revision, now=13)
    with pytest.raises(TransitionDenied):
        cancelled.resume(revision=cancelled.revision, now=14)
    with pytest.raises(TransitionDenied):
        claim(cancelled, now=14)


def test_pause_during_backoff_does_not_advance_eligibility():
    running = claim(ready())
    assert running.lease is not None
    wait = running.fail(running.lease, revision=running.revision, now=11)
    paused = wait.pause(revision=wait.revision, now=12)
    resumed = paused.resume(revision=paused.revision, now=12)
    assert resumed.state is TaskState.RETRY_WAIT and resumed.ready_at == 14
    with pytest.raises(TransitionDenied):
        claim(resumed, now=13)
    assert claim(resumed, now=14).state is TaskState.RUNNING


@pytest.mark.parametrize("action", ["fail", "expire", "pause"])
def test_exhausted_attempts_cannot_be_reset(action):
    running = claim(ready(cap=1))
    assert running.lease is not None
    if action == "fail":
        stopped = running.fail(running.lease, revision=running.revision, now=11)
    elif action == "expire":
        stopped = running.expire(revision=running.revision, now=15)
    else:
        stopped = running.pause(revision=running.revision, now=11)
    assert stopped.state is (TaskState.PAUSED if action == "pause" else TaskState.FAILED)
    with pytest.raises(TransitionDenied):
        stopped.resume(revision=stopped.revision, now=16)
    with pytest.raises(TransitionDenied):
        claim(stopped, now=16)


def test_stale_revision_time_and_wrong_lease_are_rejected():
    running = claim(ready())
    assert running.lease is not None
    other = claim(ready(task_id="other-task"))
    assert other.lease is not None
    for forged in (
        other.lease,
        LeaseRef("task-1", "worker-b", 1),
        LeaseRef("task-1", "worker-a", True),
    ):
        with pytest.raises(TransitionDenied, match="wrong"):
            running.write_checkpoint(forged, CHECKPOINT, revision=1, now=11)
    with pytest.raises(TransitionDenied, match="stale"):
        running.succeed(running.lease, RESULT, revision=0, now=11)
    with pytest.raises(TransitionDenied, match="backwards"):
        running.cancel(revision=1, now=9)
    with pytest.raises(TransitionDenied, match="SHA-256"):
        running.write_checkpoint(running.lease, "not-immutable", revision=1, now=11)


@pytest.mark.parametrize("bad", [0, -1, True, 1.5])
def test_policy_values_are_positive_exact_integers(bad):
    with pytest.raises(TransitionDenied):
        Task.new("task-1", max_attempts=bad, lease_duration=5, retry_delay=3, now=10)
