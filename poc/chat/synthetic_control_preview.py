"""Preview a fixed public-chat pause request against a synthetic scheduler snapshot."""

import re
from collections.abc import Callable
from dataclasses import dataclass

from poc.scheduler.task_state import Task, TaskState, TransitionDenied

_PAUSE = re.compile(r"暂停任务 (SYNTH-[A-Z0-9-]{1,48})")


class PreviewRejected(ValueError):
    """A message cannot become a scoped synthetic command draft."""


@dataclass(frozen=True, slots=True)
class PauseDraft:
    task_id: str
    expected_revision: int
    observed_state: TaskState


class SyntheticControlPreview:
    """The fixture host supplies scope and an M04 read interface; drafts confer no authority."""

    def __init__(self, can_view: Callable[[str], bool], load_task: Callable[[str], Task]) -> None:
        self._can_view = can_view
        self._load_task = load_task

    def preview_pause(self, message: str, *, now: int) -> PauseDraft:
        if type(message) is not str or len(message) > 64:
            raise PreviewRejected("expected an exact single synthetic pause request")
        match = _PAUSE.fullmatch(message)
        if match is None:
            raise PreviewRejected("expected an exact single synthetic pause request")
        task_id = match[1]
        if self._can_view(task_id) is not True:
            raise PreviewRejected("synthetic target unavailable for preview")
        try:
            task = self._load_task(task_id)
        except TransitionDenied:
            raise PreviewRejected("synthetic target unavailable for preview") from None
        if type(task) is not Task or task.task_id != task_id:
            raise PreviewRejected("synthetic target unavailable for preview")
        try:
            task.pause(revision=task.revision, now=now)
        except TransitionDenied:
            raise PreviewRejected("synthetic task cannot be paused at this revision") from None
        return PauseDraft(task_id, task.revision, task.state)
