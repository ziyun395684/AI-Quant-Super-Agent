import pytest
from sqlalchemy import create_engine

from poc.chat.synthetic_control_preview import PauseDraft, PreviewRejected, SyntheticControlPreview
from poc.events.store import OutboxStore
from poc.scheduler.task_journal import Action, Command, SyntheticTaskJournal
from poc.scheduler.task_state import TaskState

TARGET = "SYNTH-TASK-A"


def test_preview_reads_current_scheduler_revision_and_never_changes_task_or_events(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'preview.sqlite'}")
    try:
        journal = SyntheticTaskJournal(engine)
        journal.initialize()
        task = journal.create(TARGET, now=0, max_attempts=2, lease_duration=10, retry_delay=1)
        preview = SyntheticControlPreview(lambda target: target == TARGET, journal.load)
        assert preview.preview_pause(f"暂停任务 {TARGET}", now=0) == PauseDraft(
            TARGET, 0, TaskState.READY
        )
        assert journal.load(TARGET) == task
        assert len(OutboxStore(engine).authoritative_events()) == 1

        running = journal.transition(TARGET, Command(Action.CLAIM, 0, 1, worker_id="worker"))
        assert preview.preview_pause(f"暂停任务 {TARGET}", now=1) == PauseDraft(
            TARGET, 1, TaskState.RUNNING
        )
        assert journal.load(TARGET) == running
        assert len(OutboxStore(engine).authoritative_events()) == 2

        journal.transition(TARGET, Command(Action.PAUSE, 1, 2))
        with pytest.raises(PreviewRejected, match="cannot be paused"):
            preview.preview_pause(f"暂停任务 {TARGET}", now=2)
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    "message",
    [
        "暂停任务",
        "暂停任务 TASK-A",
        "@总指挥 暂停任务 SYNTH-TASK-A",
        "暂停任务 SYNTH-TASK-A；取消全部任务",
        "暂停任务 SYNTH-TASK-A\n",
        "取消任务 SYNTH-TASK-A",
    ],
)
def test_ambiguous_or_unsupported_text_cannot_trigger_snapshot_read(message):
    def unreachable(_):
        pytest.fail("unparsed text reached the fixture authority")

    preview = SyntheticControlPreview(unreachable, unreachable)
    with pytest.raises(PreviewRejected, match="exact single"):
        preview.preview_pause(message, now=1)


def test_out_of_scope_target_is_refused_before_read():
    def unreachable(_):
        pytest.fail("unauthorized target reached the snapshot reader")

    preview = SyntheticControlPreview(lambda _: False, unreachable)
    with pytest.raises(PreviewRejected, match="unavailable for preview"):
        preview.preview_pause(f"暂停任务 {TARGET}", now=1)
