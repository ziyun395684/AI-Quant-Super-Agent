"""Isolated, reversible stock proposal policies. No production promotion or code loading."""

import json
import os
from contextlib import contextmanager
from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from poc.audit.capability_review import assess
from poc.audit.synthetic_review import SyntheticReviewLedger
from poc.backtest.outer_study import _digest, _encode
from poc.memory.synthetic_store import MemoryRejected, ReviewedMemory
from poc.research.benchmark_design import design, synthetic_plan
from poc.research.benchmark_proposals import propose
from poc.research.research_benchmark import Benchmark, _context, _history
from poc.research.synthetic_evolution import (
    CapabilityManifest,
    EvolutionRejected,
    SyntheticEvolutionJournal,
    SyntheticReleaseEvidence,
    _require_digest,
)
from poc.research.synthetic_invalidation_bridge import ResearchQueue
from poc.research.synthetic_knowledge_lineage import (
    _register,
    _time,
    has_recorded_expiry,
    invalidate_node,
    research_node,
)
from poc.security.authz import Action, ServerAuthorizer


# Replay a synthetic calendar later than the worker fixtures. Independent of
# the execution clock used for approvals, withdrawal, and expiry.
def stock_plan():
    plan = synthetic_plan()
    days = tuple(day + timedelta(days=730) for day in plan.study.calendar)
    return replace(plan, study=replace(plan.study, days=days, calendar=days, visible_at=days))


def _method(arm):
    if type(arm) is not str or arm not in ("C", "D"):
        raise EvolutionRejected("only sealed research methods C and D are available")
    return _digest(["T27", arm, design(stock_plan())[0]["proposals"]])


_BASE = CapabilityManifest(
    _digest([]), _method("D"), _digest("LAB_OFFLINE_STOCK_MOCK"), _digest("T33.v1")
)
_STAGES = ("TESTED", "JUDGED", "RELEASED", "ROLLED_BACK")


def _offline():
    if (
        os.getenv("LAB_OFFLINE", "1") != "1"
        or os.getenv("AQS_PROFILE", "LAB_OFFLINE") != "LAB_OFFLINE"
    ):
        raise EvolutionRejected("offline synthetic stock lab only")


def _read_panel(trial):
    try:
        return trial.read()
    except (KeyError, IndexError, TypeError, FileNotFoundError) as exc:
        raise EvolutionRejected("incomplete frozen benchmark evidence") from exc


def _identity(person):
    return [_digest(person.subject_id), _digest(person.credential_id)]


def _independent(actor, *others):
    if any(actor[0] == other[0] or actor[1] == other[1] for other in others):
        raise EvolutionRejected("separate principal and credential required")


def _manifest(package):
    return replace(_BASE, knowledge=_digest(package), capability=_method(package["method"]))


def _sources(package):
    direct = research_node("M", package["lesson"]["key"])
    rollback = package["rollback"]
    if rollback == asdict(_BASE):
        return (direct,)
    return direct, research_node("S", rollback["knowledge"])


class _Unavailable(EvolutionRejected):
    """Prior invalidation must remain committed when a live read is denied."""


class StockEvolutionLab:
    """Host-owned credentials, clock and SQLite path. The caller supplies no scores or executable."""

    def __init__(self, database: Path, authority: ServerAuthorizer, *, clock=None):
        _offline()
        if str(database).startswith(("//", chr(92) * 2)) or database.is_symlink():
            raise EvolutionRejected("local lab database required")
        self.database = database.resolve()
        self._authority = authority
        self._clock = clock if clock is not None else lambda: datetime.now(UTC)
        self.reference = self.database.with_suffix(self.database.suffix + ".reference")
        self.memory = ReviewedMemory(self.database)
        self._queue = ResearchQueue(self.database, self.memory)
        self._reviews = SyntheticReviewLedger(self.database, research_database=self.database)
        self.journal = SyntheticEvolutionJournal(self.database, _BASE)
        with self._reviews.research_transaction(self.database) as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS stock_packages(
                package_id TEXT PRIMARY KEY, node TEXT UNIQUE NOT NULL, body TEXT NOT NULL,
                invalidated_at TEXT, reason TEXT)""")
            conn.execute("""CREATE TABLE IF NOT EXISTS stock_steps(
                package_id TEXT NOT NULL REFERENCES stock_packages, stage TEXT NOT NULL,
                document TEXT NOT NULL, seal TEXT UNIQUE NOT NULL, PRIMARY KEY(package_id,stage))""")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS stock_clock(id INTEGER PRIMARY KEY, observed TEXT NOT NULL)"
            )
            self._current(conn)

    def _observe(self, conn):
        """Advance the execution watermark on every read in the current transaction."""
        now = self._clock()
        stamp = _time(now)
        prior = conn.execute("SELECT observed FROM stock_clock WHERE id=1").fetchone()
        if prior and prior[0] > stamp:
            raise EvolutionRejected("execution clock regressed")
        written = conn.execute("INSERT OR REPLACE INTO stock_clock VALUES(1,?)", (stamp,))
        if written.rowcount != 1 or conn.execute(
            "SELECT observed FROM stock_clock WHERE id=1"
        ).fetchone() != (stamp,):
            raise EvolutionRejected("execution clock was not stored")
        return now

    def _revalidate(self, conn, pid, package):
        """Observe completion before expiry propagation or accepting a result."""
        finished = self._observe(conn)
        self._live(conn, pid, package, finished)
        return finished

    @contextmanager
    def _transaction(self, credential, action):
        _offline()
        actor = _identity(self._authority.require(credential, action))
        with self._reviews.research_transaction(self.database) as conn:
            self._queue._require_sync(conn)
            self._current(conn)
            now = self._observe(conn)
            denial = None
            try:
                yield conn, actor, now
            except _Unavailable as exc:
                # Only a confirmed invalidation may survive a refused operation.
                # Complete the normal transaction checks before reporting it.
                denial = exc
            _offline()
            if _identity(self._authority.require(credential, action)) != actor:
                raise EvolutionRejected("operator changed during review")
            self._current(conn)
        if denial is not None:
            raise denial

    def benchmark(self, pid):
        _require_digest(pid)
        plan = stock_plan()
        study = replace(plan.study, mission="SYNTH-" + pid[:36].upper())
        root = self.database.with_suffix(self.database.suffix + ".trial") / pid[:24]
        if root.parent.is_symlink() or root.resolve() != root:
            raise EvolutionRejected("trial workspace changed")
        return Benchmark(root, replace(plan, study=study))

    def _lesson(self, conn, key, scope, now):
        data = self.memory.require(
            key,
            actor="A00",
            scope=scope,
            research_at=stock_plan().study.calendar[0],
            now=now,
            connection=conn,
        )
        if (
            data["kind"] != "EXPERIMENT"
            or data["cause"] != "SUCCESS"
            or data["market"] != "STOCK"
            or data["owner"] != "A09"
        ):
            raise EvolutionRejected("reviewed successful stock experiment required")
        _, digest, created, verified, _ = self.memory._record(conn, key)
        return {
            "key": key,
            "digest": digest,
            "source": data["source"],
            "created": created,
            "verified": verified,
            "versions": data["versions"],
            "expires": data["expires_at"],
        }

    @staticmethod
    def _load(conn, pid):
        _require_digest(pid)
        row = conn.execute(
            "SELECT body,node,invalidated_at FROM stock_packages WHERE package_id=?", (pid,)
        ).fetchone()
        if not row:
            raise EvolutionRejected("unknown package")
        package = json.loads(row[0])
        if _digest(package) != pid or row[1] != research_node("S", pid):
            raise EvolutionRejected("package evidence changed")
        steps = {}
        previous = pid
        at = package["created"]
        for stage, raw, seal in conn.execute(
            "SELECT stage,document,seal FROM stock_steps WHERE package_id=? ORDER BY rowid", (pid,)
        ):
            step = json.loads(raw)
            if (
                len(steps) >= len(_STAGES)
                or stage != _STAGES[len(steps)]
                or step["stage"] != stage
                or step["previous"] != previous
                or step["at"] < at
                or _digest(step) != seal
            ):
                raise EvolutionRejected("inconsistent package history")
            steps[stage] = step
            previous = seal
            at = step["at"]
        return package, steps, row[2]

    @staticmethod
    def _append(conn, pid, steps, stage, actor, now, body):
        previous = _digest(next(reversed(steps.values()))) if steps else pid
        step = {
            "stage": stage,
            "actor": actor,
            "at": _time(now),
            "body": body,
            "previous": previous,
        }
        conn.execute(
            "INSERT INTO stock_steps VALUES(?,?,?,?)", (pid, stage, _encode(step), _digest(step))
        )
        if StockEvolutionLab._load(conn, pid)[1] != steps | {stage: step}:
            raise EvolutionRejected("package event was not stored")

    def _current(self, conn):
        """Reconcile every committed switch with the sealed package steps, including rollback."""
        actual = conn.execute(
            "SELECT revision,digest,manifest,action,level,review_ref,test_ref "
            "FROM synthetic_evolution_releases ORDER BY revision"
        ).fetchall()
        expected = [(0, _BASE.digest, _BASE._encode(), "baseline", None, None, None)]
        previous, active, arm = _BASE, None, "D"
        for pid, stage in conn.execute(
            "SELECT package_id,stage FROM stock_steps WHERE stage IN ('RELEASED','ROLLED_BACK') ORDER BY rowid"
        ):
            package, steps, _ = self._load(conn, pid)
            step = steps[stage]
            revision = len(expected)
            if step["body"] != {"revision": revision}:
                raise EvolutionRejected("revision gap")
            _independent(step["actor"], package["author"])
            if stage == "RELEASED":
                if (
                    package["rollback"] != asdict(previous)
                    or package["previous"] != arm
                    or package["base_revision"] != revision - 1
                    or not steps["JUDGED"]["body"]["eligible"]
                ):
                    raise EvolutionRejected("unverified release basis")
                method = package["method"]
                previous, active, arm = _manifest(package), pid, method
                action = "activate"
                review = _digest(steps["JUDGED"])
            else:
                if pid != active or package["rollback"] != asdict(_BASE):
                    raise EvolutionRejected("invalid rollback target")
                previous, active, arm = _BASE, None, "D"
                action = "rollback"
                review = _digest([pid, revision - 1, step["actor"], step["at"], "ROLLBACK"])
            expected.append(
                (
                    revision,
                    previous.digest,
                    previous._encode(),
                    action,
                    "L2",
                    review,
                    _digest(steps["TESTED"]),
                )
            )
        if actual != expected:
            raise EvolutionRejected("release journal differs from reviewed history")
        return self.journal._current(conn), active, arm

    def _live(self, conn, pid, package, now):
        node = research_node("S", pid)
        lesson = package["lesson"]
        sources = _sources(package)
        _register(conn, node, sources, package["created"], existing_only=True)
        if conn.execute(
            "SELECT 1 FROM stock_packages WHERE package_id=? AND invalidated_at IS NOT NULL", (pid,)
        ).fetchone():
            raise _Unavailable("package needs revalidation")
        if len(sources) > 1:
            prior = package["rollback"]["knowledge"]
            basis, steps, _ = self._load(conn, prior)
            if (
                "RELEASED" not in steps
                or steps["RELEASED"]["body"]["revision"] != package["base_revision"]
                or basis["base_revision"] + 1 != package["base_revision"]
                or asdict(_manifest(basis)) != package["rollback"]
                or basis["scope"] != package["scope"]
            ):
                raise EvolutionRejected("inconsistent predecessor")
            if "ROLLED_BACK" in steps:
                raise _Unavailable("predecessor rolled back")
            self._live(conn, prior, basis, now)
            self._approved(prior, basis, steps)
        try:
            valid = self._lesson(conn, lesson["key"], package["scope"], now) == lesson
        except MemoryRejected:
            valid = False
        revoked = conn.execute(
            "SELECT 1 FROM synthetic_veto_subjects WHERE subject IN (?,?)", (pid, lesson["source"])
        ).fetchone()
        if (
            not valid
            or revoked
            or conn.execute(
                "SELECT 1 FROM synthetic_knowledge_invalidations WHERE node=?", (node,)
            ).fetchone()
        ):
            invalidate_node(conn, node, "INVALID_UPGRADE_SOURCE", now)
            raise _Unavailable("withdrawn or expired source")

    def freeze(self, credential, memory_id, *, scope, hypothesis, method="C"):
        """A proposal depends on a reviewed L1 observation. No model-defined policy is loaded."""
        _method(method)
        if (
            type(hypothesis) is not str
            or not hypothesis.strip()
            or len(hypothesis) > 256
            or not hypothesis.isprintable()
        ):
            raise EvolutionRejected("bounded hypothesis required")
        with self._transaction(credential, Action.PROPOSE_CORE_CHANGE) as (conn, actor, now):
            current, active, arm = self._current(conn)
            if active:
                package, steps, _ = self._load(conn, active)
                self._live(conn, active, package, now)
                self._approved(active, package, steps)
                if package["scope"] != scope:
                    raise EvolutionRejected("unrelated stock scope")
            if method == arm:
                raise EvolutionRejected("no capability change")
            try:
                lesson = self._lesson(conn, memory_id, scope, now)
            except MemoryRejected as exc:
                # Selection can discover expiry in an ancestor. No package or
                # trial exists yet, so retain only a verified expiry denial.
                if has_recorded_expiry(conn, memory_id, now):
                    raise _Unavailable("expired experiment source") from exc
                raise
            package = {
                "level": "L2",
                "scope": scope,
                "lesson": lesson,
                "author": actor,
                "hypothesis": hypothesis,
                "method": method,
                "previous": arm,
                "base_revision": current.revision,
                "rollback": asdict(current.manifest),
                "created": _time(now),
                "design": _digest(design(stock_plan())[0]),
            }
            pid = _digest(package)
            if conn.execute(
                "SELECT 1 FROM synthetic_veto_subjects WHERE subject IN (?,?)",
                (lesson["source"], pid),
            ).fetchone():
                raise EvolutionRejected("vetoed package")
            node = research_node("S", pid)
            sources = _sources(package)
            _register(conn, node, sources, package["created"])
            _register(conn, node, sources, package["created"], existing_only=True)
            conn.execute(
                "INSERT INTO stock_packages VALUES(?,?,?,NULL,NULL)", (pid, node, _encode(package))
            )
            self._load(conn, pid)
            benchmark = self.benchmark(pid)
            if benchmark.root.exists():
                raise EvolutionRejected("new shadow experiment required")
            benchmark.freeze()
            return pid

    def _ready(self, conn, pid, now, expected):
        package, steps, _ = self._load(conn, pid)
        if tuple(steps) != _STAGES[:expected]:
            raise EvolutionRejected("wrong release phase")
        current, _, arm = self._current(conn)
        if (
            package["base_revision"] != current.revision
            or package["rollback"] != asdict(current.manifest)
            or package["previous"] != arm
            or package["design"] != _digest(design(stock_plan())[0])
        ):
            raise EvolutionRejected("stale release basis")
        self._live(conn, pid, package, now)
        return package, steps

    def shadow(self, credential, pid):
        with self._transaction(credential, Action.ASSIGN_RESEARCH_TASK) as (conn, actor, now):
            package, steps = self._ready(conn, pid, now, 0)
            _independent(actor, package["author"])
            trial = self.benchmark(pid)
            if {p.name for p in trial.root.iterdir()} != {"plan.json", "frozen.json"}:
                raise EvolutionRejected("shadow already started")
            report = trial.run()
            now = self._revalidate(conn, pid, package)
            body = {"experiment": report["experiment"], "panel": _digest(report)}
            self._append(conn, pid, steps, "TESTED", actor, now, body)
            return body

    def _replay(self, pid, package, steps):
        trial = self.benchmark(pid)
        report = _read_panel(trial)
        evidence = steps["TESTED"]["body"]
        if evidence != {"experiment": report["experiment"], "panel": _digest(report)}:
            raise EvolutionRejected("shadow receipt changed")
        return assess(report, trial.plan, package["previous"], package["method"])

    def judge(self, credential, pid):
        """The host reopens the trial, independently checks accounting and records its ruling."""
        with self._transaction(credential, Action.APPROVE_AUTHORIZATION) as (conn, actor, now):
            package, steps = self._ready(conn, pid, now, 1)
            _independent(actor, package["author"], steps["TESTED"]["actor"])
            verdict = self._replay(pid, package, steps)
            now = self._revalidate(conn, pid, package)
            self._append(conn, pid, steps, "JUDGED", actor, now, verdict)
            return verdict

    def _approved(self, pid, package, steps):
        tested = steps["TESTED"]
        judged = steps["JUDGED"]
        _independent(tested["actor"], package["author"])
        _independent(judged["actor"], tested["actor"], package["author"])
        verdict = self._replay(pid, package, steps)
        if not verdict["eligible"] or _encode(verdict) != _encode(judged["body"]):
            raise EvolutionRejected("upgrade failed regression or independent review")
        return _digest(judged), _digest(tested)

    def publish(self, credential, pid):
        """Only this private synthetic journal can switch methods."""
        with self._transaction(credential, Action.APPROVE_AUTHORIZATION) as (conn, actor, now):
            package, steps = self._ready(conn, pid, now, 2)
            _independent(actor, package["author"])
            review, test = self._approved(pid, package, steps)
            now = self._revalidate(conn, pid, package)
            target = _manifest(package)
            evidence = SyntheticReleaseEvidence(
                package["base_revision"], target.digest, review, test
            )
            state = self.journal._transition(conn, target, evidence)
            self._append(conn, pid, steps, "RELEASED", actor, now, {"revision": state.revision})
            return state

    def rollback(self, credential, *, revision):
        with self._transaction(credential, Action.APPROVE_AUTHORIZATION) as (conn, actor, now):
            current, pid, _ = self._current(conn)
            if type(revision) is not int or revision != current.revision or not pid:
                raise EvolutionRejected("expected the current published version")
            package, steps, _ = self._load(conn, pid)
            _independent(actor, package["author"])
            target = CapabilityManifest(**package["rollback"])
            if package["base_revision"] != revision - 1 or target != _BASE:
                raise EvolutionRejected("no verified stable baseline")
            rollback = _digest([pid, revision, actor, _time(now), "ROLLBACK"])
            state = self.journal._transition(
                conn,
                target,
                SyntheticReleaseEvidence(
                    revision, target.digest, rollback, _digest(steps["TESTED"])
                ),
                rollback=True,
            )
            self._append(conn, pid, steps, "ROLLED_BACK", actor, now, {"revision": state.revision})
            return state

    def status(self, credential, pid):
        with self._transaction(credential, Action.VIEW_AUTHORIZED_PROGRESS) as (conn, _, now):
            package, steps, _ = self._load(conn, pid)
            if "ROLLED_BACK" in steps:
                return "ROLLED_BACK"
            try:
                self._live(conn, pid, package, now)
            except _Unavailable:
                return "INVALIDATED" if "RELEASED" in steps else "RECHECK"
            if "RELEASED" in steps:
                return "RELEASED"
            if "JUDGED" in steps:
                return "APPROVED" if steps["JUDGED"]["body"]["eligible"] else "REJECTED"
            if steps:
                return "TESTED"
            # Frozen trials with a started marker cannot be run again.
            return (
                "INTERRUPTED" if (self.benchmark(pid).root / "started.json").exists() else "PENDING"
            )

    def recommend(self, credential, *, scope, block):
        """Execute the active ranker on a separate frozen fixture with only earlier D outcomes."""
        with self._transaction(credential, Action.VIEW_AUTHORIZED_PROGRESS) as (conn, _, now):
            _, pid, arm = self._current(conn)
            if pid:
                package, steps, _ = self._load(conn, pid)
                if scope != package["scope"]:
                    raise EvolutionRejected("unrelated stock scope")
                self._live(conn, pid, package, now)
                self._approved(pid, package, steps)
            plan = stock_plan()
            manifest, series = design(plan)
            if type(block) is not int or not 0 <= block < len(series["main"]):
                raise EvolutionRejected("outside frozen stock panel")
            report = _read_panel(Benchmark(self.reference, plan))
            experiment = _digest(manifest)
            history = ()
            if arm == "D":
                earlier = report["blocks"][:block]
                if any(
                    r["window"]["outer"][1] >= report["blocks"][block]["window"]["train"][0]
                    for r in earlier
                ):
                    raise EvolutionRejected("prior block unavailable")
                history = _history(earlier, _digest([experiment, "main", arm]))
            context = _context(
                plan, experiment, "main", block, arm, series["main"][block]["train"], history
            )
            if pid:
                self._revalidate(conn, pid, package)
            return propose(**context)
