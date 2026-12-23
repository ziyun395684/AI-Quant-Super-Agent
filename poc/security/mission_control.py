"""Host-authorized, versioned operations for registered offline stock workers."""

from sqlalchemy import select

from poc.scheduler.mission_worker import WorkerRejected, _binding, _digest
from poc.scheduler.task_wakeup import MissionWakeups
from poc.security.application import SafetyControlApplication
from poc.security.authz import Action, Role
from poc.security.control import operation_mode, service_stop_ack


class CommandConflict(ValueError):
    """A safe, bounded rejection code for the console."""


_PERMISSIONS = {
    "START": Action.ASSIGN_RESEARCH_TASK,
    "PAUSE": Action.PAUSE_ABNORMAL_TASK,
    "RESUME": Action.APPROVE_AUTHORIZATION,
    "STOP": Action.EMERGENCY_STOP,
    "APPROVE": Action.APPROVE_AUTHORIZATION,
    "REJECT": Action.APPROVE_AUTHORIZATION,
}


class MissionControl:
    """The trusted host selects a principal. The client can only narrow the request."""

    def __init__(self, worker, authorizer, credential):
        self.worker = worker
        self.auth = authorizer
        self.credential = credential
        self.safety = SafetyControlApplication(worker.control, authorizer)

    def inspect(self, conn, mid):
        principal = self.auth.require(self.credential, Action.VIEW_AUTHORIZED_PROGRESS)
        worker = self.worker
        doc = worker._load(conn, mid)
        ctl = worker.control._require_state(conn)
        current = conn.execute(
            select(operation_mode).where(operation_mode.c.singleton_id == "global")
        ).one()
        policy = doc["console"]
        mode = policy["mode"]
        now = worker._now()
        limit = worker._limit(conn, doc, now)
        version = _digest(
            [
                mid,
                doc["binding"],
                policy["instance"],
                doc["revision"],
                ctl.status,
                ctl.fencing_token,
                current.mode,
                current.revision,
            ]
        )
        # Missing input remains visible even when STOP takes precedence.
        try:
            data = (
                "READY" if _binding(*worker.projects[mid]) == doc["binding"] else "SOURCE_CHANGED"
            )
        except (OSError, WorkerRejected):
            data = "SOURCE_UNAVAILABLE"
        enabled = []
        proposal = policy["proposal"]
        next_round = doc["rounds"] + 1
        queued = str(next_round) in policy["grants"]
        if principal.role == Role.HUMAN_ADMIN and ctl.status == "RUNNING":
            if not limit and mode == current.mode and current.revision == doc["mode"]:
                if doc["state"] == "PAUSED" and not worker._has_pending(doc):
                    enabled.append("RESUME")
                if doc["state"] in ("WAITING", "RUNNING") and not policy["pausing"]:
                    enabled.append("PAUSE")
                if doc["state"] == "WAITING" and not queued and not doc["pending"]:
                    enabled.extend(["APPROVE", "REJECT"] if proposal else ["START"])
            enabled.append("STOP")
        pending = (
            conn.execute(
                select(service_stop_ack.c.service_id).where(
                    service_stop_ack.c.fencing_token == ctl.fencing_token,
                    service_stop_ack.c.status == "PENDING",
                )
            )
            .scalars()
            .all()
        )
        return doc, {
            "id": mid,
            "mode": mode,
            "revision": doc["revision"],
            "version": version,
            "state": doc["state"],
            "reason": limit[1]
            if limit and doc["state"] not in ("STOPPED", "FAILED", "COMPLETED")
            else doc["reason"],
            "actions": enabled,
            "data": data,
            "queued": queued,
            "pausing": policy["pausing"],
            "proposal": proposal,
            "direction": self.worker.projects[mid][0].pool_ref,
            "operator": principal.role == Role.HUMAN_ADMIN,
            "control": {
                "status": ctl.status,
                "fence": ctl.fencing_token,
                "pending": pending,
                "mode": current.mode,
                "modeRevision": current.revision,
            },
        }

    def apply(self, mid, *, action, version, mode, direction=None, proposal=None):
        if action not in _PERMISSIONS:
            raise CommandConflict("UNKNOWN_ACTION")
        principal = self.auth.require(self.credential, _PERMISSIONS[action])
        if principal.role != Role.HUMAN_ADMIN:
            raise PermissionError("operator required")
        if proposal is not None and action not in ("APPROVE", "REJECT"):
            raise CommandConflict("UNRELATED_PROPOSAL")
        if direction is not None and (mode != "GUIDED" or action != "START"):
            raise CommandConflict("UNRELATED_DIRECTION")

        def check(conn):
            if principal != self.auth.require(self.credential, _PERMISSIONS[action]):
                raise PermissionError("identity changed")
            doc, view = self.inspect(conn, mid)
            if version != view["version"] or mode != view["mode"]:
                raise CommandConflict("STALE_VERSION")
            if action not in view["actions"]:
                raise CommandConflict("ACTION_NOT_AVAILABLE")
            return doc, view

        if action == "STOP":
            return self.safety.request_emergency_stop(
                self.credential,
                reason="offline operator requested scheduler stop",
                precondition=check,
            )
        worker = self.worker
        with worker._write() as conn:
            worker._require_full_registry(conn)
            doc, view = check(conn)
            now = worker._now()
            if worker._limit(conn, doc, now):
                raise CommandConflict("LIMIT_REACHED")
            policy = doc["console"]
            until = min(doc["deadline"], doc["policy"]["approved_until"])
            n = doc["rounds"] + 1
            if action == "PAUSE":
                if doc["state"] == "RUNNING":
                    policy["pausing"] = True
                    doc["reason"] = "PAUSE_AFTER_ROUND"
                else:
                    doc.update(state="PAUSED", reason="OPERATOR_PAUSE")
            elif action == "RESUME":
                doc.update(state="WAITING", reason="MANUAL_RESUME")
            elif action == "START" and mode == "APPROVAL":
                # Limit the human proposal to half a scheduler lease period.
                # A grant never extends the separate worker lease.
                expiry = min(now + worker.ttl // 2, until)
                policy["proposal"] = {
                    "id": _digest([version, doc["windows"][n - 1], n, expiry]),
                    "round": n,
                    "window": doc["windows"][n - 1],
                    "until": expiry,
                }
                doc["reason"] = "WAIT_APPROVAL"
            else:
                if mode == "GUIDED" and direction != view["direction"]:
                    raise CommandConflict("DIRECTION_REQUIRED")
                if mode == "APPROVAL":
                    bound = policy["proposal"]
                    if (
                        not bound
                        or bound["id"] != proposal
                        or bound["round"] != n
                        or bound["window"] != doc["windows"][n - 1]
                        or now >= bound["until"]
                    ):
                        raise CommandConflict("APPROVAL_MISMATCH")
                    until = bound["until"]
                    policy["proposal"] = None
                if action == "REJECT":
                    doc["reason"] = "OPERATOR_REJECTED"
                else:
                    last = n if mode == "APPROVAL" else min(n + 1, len(doc["windows"]))
                    for number in range(n, last + 1):
                        window = doc["windows"][number - 1]
                        if MissionWakeups.read(conn, mid, number, window):
                            raise WorkerRejected("duplicate window")
                        MissionWakeups.publish(conn, mid, number, window, now)
                        event = MissionWakeups.read(conn, mid, number, window)
                        policy["grants"][str(number)] = {
                            "event": event.event_id,
                            "until": until,
                            "direction": direction,
                            "proposal": proposal,
                            "actor": principal.subject_id,
                        }
                    doc["reason"] = "WINDOW_QUEUED"
            policy["last"] = {
                "actor": principal.subject_id,
                "action": action,
                "at": now,
                "proposal": proposal,
            }
            worker._save(conn, doc, now)
            if self.auth.require(self.credential, _PERMISSIONS[action]) != principal:
                raise PermissionError("identity changed")
