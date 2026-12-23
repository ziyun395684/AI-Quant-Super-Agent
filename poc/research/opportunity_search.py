"""Training-only research selection, paired controls and scoped trial identities."""

from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import datetime
from hashlib import sha256

from poc.model_gateway.research_roles_v2 import RoleRequestV2, messages_for, role_reservation
from poc.research import opportunity_usage
from poc.research.hypothesis_contract import rank_opportunities, score_opportunity
from poc.research.opportunity_probe import (
    compare_training,
    logic_key,
    structure_key,
    training_holding,
)
from poc.research.strategy_spec_v2 import DEFAULT_REGISTRY, MAX_HELD_SESSIONS, MAX_INT, MAX_WINDOW
from poc.scheduler.agent_roster import AgentId

LEGACY_SCHEMA = "AutonomousRoundArchive.v5"
PREVIOUS_SCHEMA = "AutonomousRoundArchive.v6"
SCHEMA = opportunity_usage.SCHEMA
SCHEMAS = (LEGACY_SCHEMA, PREVIOUS_SCHEMA, SCHEMA)
STOP = frozenset({"DUPLICATE_LOGIC", "INSUFFICIENT_HISTORY", "FACTOR_FAILED"})
_TRAINING = """CREATE TABLE IF NOT EXISTS aqs_training_trials(
    scope TEXT NOT NULL, symbol TEXT NOT NULL, cutoff TEXT NOT NULL,
    logic TEXT NOT NULL, evidence TEXT NOT NULL, receipt TEXT NOT NULL,
    digest TEXT NOT NULL, PRIMARY KEY(scope,logic,evidence))"""


def digest(value):
    return sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def scope_key(pool, execution, evaluation, *, legacy=False):
    # v1 receipts do not prove which hypothesis bound was enforced. Do not
    # infer a holding horizon from coincidental fills in a historical trace.
    version = "training-v1" if legacy else "training-v2"
    return digest(["STOCK", "1d", pool, execution, evaluation, "LAB_OFFLINE", version])


def _receipt(row):
    if row is None:
        return None
    scope, symbol, cutoff, logic, evidence, payload, checksum = row
    obj = json.loads(payload)
    if digest(obj) != checksum or [
        obj[k] for k in ("scope", "symbol", "cutoff", "logic_key", "evidence_digest")
    ] != [scope, symbol, cutoff, logic, evidence]:
        raise ValueError("inconsistent training receipt")
    return {**obj, "digest": checksum}


def prior_trials(db, scope, scan):
    """Only completed training comparisons in this host's local research scope."""
    result = {}
    with closing(sqlite3.connect(db)) as conn:
        if not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='aqs_training_trials'"
        ).fetchone():
            return result
        for item in scan.candidates:
            prior = _receipt(
                conn.execute(
                    """SELECT * FROM aqs_training_trials WHERE scope=? AND symbol=? AND cutoff<=?
                ORDER BY cutoff DESC,rowid DESC LIMIT 1""",
                    (scope, item.symbol, item.as_of.isoformat()),
                ).fetchone()
            )
            if prior:
                validate_prior(prior, scope, item.symbol, item.as_of)
                result[item.symbol] = prior
    return result


def ablation(spec):
    """Remove volume confirmation while keeping timing, sizing, exits and risk fixed."""
    entry = spec["entry"]
    if entry[0] == "and":
        price = [term for term in entry[1:] if '"volume_lots"' not in json.dumps(term)]
        if price and len(price) < len(entry) - 1:
            return {**spec, "entry": price[0] if len(price) == 1 else ["and", *price]}

    # Otherwise use one-day persistence of a field already present in the proposal.
    def fields(node):
        if node[0] == "field":
            yield node
        for child in node[1:]:
            if isinstance(child, list):
                yield from fields(child)

    field = next(fields(entry), None)
    if field is None:
        return spec
    return {**spec, "entry": ["gt", field, ["lag", field, 1]]}


def _signature(comparison):
    return [
        [r["available"], r["entry"], r["exit"], r["units"], r["effective_target"]]
        for r in comparison["candidate"]
    ]


def _match(comparison, receipt):
    """Only previously executed candidates with identical training snapshots are peers."""
    pairs = [
        (a, b)
        for a, b in zip(_signature(comparison), receipt["signature"], strict=True)
        if a[0] and b[0]
    ]
    if not pairs:
        return None
    signal = sum(a[1:3] == b[1:3] for a, b in pairs) / len(pairs)
    behavior = sum(a[3:] == b[3:] for a, b in pairs) / len(pairs)
    return {
        "signal_similarity": signal,
        "behavior_similarity": behavior,
        "sessions": len(pairs),
        "execution_id": receipt["execution_id"],
        "source": receipt,
    }


def _grade(comparison, peers, same_structure):
    """Keep the closest trace and any structure predecessor. Neither authorizes admission."""
    matches = filter(None, (_match(comparison, r) for r in peers))
    closest = max(
        matches,
        key=lambda x: (
            max(x["behavior_similarity"], x["signal_similarity"]),
            x["behavior_similarity"],
            x["signal_similarity"],
        ),
        default=None,
    )
    comparison.update(peer=closest, structure_source=same_structure)
    if comparison["priority_after"] is None:
        return comparison
    if closest:
        similarity = max(closest["behavior_similarity"], closest["signal_similarity"])
        comparison["priority_after"] = min(comparison["priority_after"], 1 / (1 + similarity))
        if similarity == 1:
            comparison.update(reason="BEHAVIOR_SIMILAR", novel_logic=False)
    if same_structure:
        reason = (
            "RETEST" if same_structure["logic_key"] == comparison["logic_key"] else "PARAMETER_ONLY"
        )
        comparison.update(reason=reason, novel_logic=False)
    return comparison


def _training_receipt(scope_id, symbol, cutoff, evidence, execution, pattern, comparison):
    return {
        "scope": scope_id,
        **(
            {"effective_holding": comparison["effective_holding"]}
            if comparison["schema"] == "TrainingComparison.v2"
            else {}
        ),
        "symbol": symbol,
        "cutoff": cutoff,
        "logic_key": comparison["logic_key"],
        "structure_key": comparison["structure_key"],
        "signature": _signature(comparison),
        "pattern": pattern,
        "evidence_digest": evidence,
        "execution_id": execution,
        "result": comparison["reason"],
        "comparison_digest": digest(comparison),
        "priority": comparison["priority_after"],
    }


def _check_identity(record, logic, shape, holding):
    if record["logic_key"] == logic and (
        record["structure_key"] != shape or record["effective_holding"] != holding
    ):
        raise ValueError("inconsistent training identity")


def run_comparison(
    db, *, scope_id, pool, candidate, execution, spec, hypothesis, bars, scope, progress, guard=None
):
    """Serialize the scientific check and both training runs before any OOS access."""
    key = logic_key(spec, hypothesis=hypothesis, scope=scope)
    shape = structure_key(spec)
    holding = training_holding(spec, hypothesis, scope)
    evidence = candidate.data_digest
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(_TRAINING)
        row = conn.execute(
            "SELECT * FROM aqs_training_trials WHERE scope=? AND logic=? AND evidence=?",
            (scope_id, key, evidence),
        ).fetchone()
        if row:
            existing = _receipt(row)
            validate_prior(existing, scope_id, candidate.symbol, candidate.as_of)
            _check_identity(existing, key, shape, holding)
            return {
                "duplicate": True,
                "logic_key": key,
                "evidence_digest": evidence,
                "source": existing,
            }
        cutoff = candidate.as_of.isoformat()
        peers = []
        prior = None
        # A different authorized instrument is new evidence, not a new expression.
        # Behavioral peers, by contrast, must have exactly the same training input.
        placeholders = ",".join("?" for _ in pool)
        for row in conn.execute(
            f"""SELECT * FROM aqs_training_trials WHERE scope=? AND symbol IN ({placeholders})
               AND cutoff<=? ORDER BY cutoff DESC,rowid DESC""",
            (scope_id, *pool, cutoff),
        ):
            trial = _receipt(row)
            validate_prior(trial, scope_id, trial["symbol"], candidate.as_of)
            _check_identity(trial, key, shape, holding)
            if trial["symbol"] == candidate.symbol and trial["evidence_digest"] == evidence:
                peers.append(trial)
            if trial["structure_key"] == shape and (
                prior is None or (prior["logic_key"] != key and trial["logic_key"] == key)
            ):
                prior = trial
        if guard is not None:
            guard()
        comparison = compare_training(spec, ablation(spec), hypothesis, bars, scope, guard=guard)
        _grade(comparison, peers, prior)
        # Preserve completed work outside the SQLite transaction. Only rows
        # visible after commit are eligible for future scientific comparisons.
        progress["comparison"] = comparison
        receipt = _training_receipt(
            scope_id,
            candidate.symbol,
            cutoff,
            evidence,
            execution,
            observations(bars)["pattern"],
            comparison,
        )
        checksum = digest(receipt)
        progress["training_receipt"] = {"state": "WRITE_FAILED", "digest": checksum}
        if guard is not None:
            guard()
        written = conn.execute(
            "INSERT INTO aqs_training_trials VALUES(?,?,?,?,?,?,?)",
            (
                scope_id,
                candidate.symbol,
                cutoff,
                key,
                evidence,
                json.dumps(receipt),
                checksum,
            ),
        )
        stored = conn.execute(
            "SELECT * FROM aqs_training_trials WHERE scope=? AND logic=? AND evidence=?",
            (scope_id, key, evidence),
        ).fetchone()
        if written.rowcount != 1 or stored != (
            scope_id,
            candidate.symbol,
            cutoff,
            key,
            evidence,
            json.dumps(receipt),
            checksum,
        ):
            raise sqlite3.IntegrityError("missing or inconsistent training receipt")
        if guard is not None:
            guard()
    progress["training_receipt"]["state"] = "COMMITTED"
    return comparison


def observations(bars):
    """Find earlier matches to the terminal observation. Only labeled training pairs count."""

    def direction(i, field):
        diff = bars[i][field] - bars[i - 1][field]
        return "gt" if diff > 0 else "lt" if diff < 0 else "flat"

    def pair(i):
        return [direction(i, "close"), direction(i, "volume_lots")]

    pattern = pair(len(bars) - 1)
    matches = [i for i in range(1, len(bars) - 1) if pair(i) == pattern]
    counter = [i for i in matches if bars[i + 1]["close"] <= bars[i]["close"]]
    if len(bars) < 4:
        reason = "INSUFFICIENT_HISTORY"
    elif "flat" in pattern:
        reason = "NO_SIGNAL"
    elif matches and len(matches) == len(counter):
        reason = "FACTOR_FAILED"
    else:
        reason = None
    return {"pattern": pattern, "matches": matches, "counterexamples": counter, "reason": reason}


def rank_topics(nominations, screen, bar_map, history):
    rows = {}
    scores = []
    for topic, opportunity in nominations.items():
        symbol = topic.removeprefix("TOPIC-")
        observation = observations(bar_map[symbol])
        prior = history.get(symbol)
        changed = prior and prior["evidence_digest"] != screen["symbols"][symbol]["data_digest"]
        negatives = len(observation["counterexamples"])
        matches = len(observation["matches"])
        reason = observation["reason"]
        if reason:
            action = "ABANDON"
        elif changed and prior["pattern"] == observation["pattern"]:
            action = "RETEST"
        elif negatives:
            action = "CHALLENGE"
        else:
            action = "EXPLORE"
        # Relative priorities, never a performance or asset qualification threshold.
        novelty = (
            0 if reason else (prior["priority"] if prior and prior["priority"] is not None else 1)
        )
        scores.append(
            score_opportunity(
                opportunity,
                novelty=novelty,
                testability=1 - negatives / max(1, matches),
                cost=0,
                expected_information=matches / (len(bar_map[symbol]) - 2),
            )
        )
        rows[opportunity.opportunity_id] = {
            "topic": topic,
            "action": action,
            **observation,
            "evidence_digest": screen["symbols"][symbol]["data_digest"],
            "prior_ref": prior["digest"] if prior else None,
            "mechanism": "Volume conditions distinguish continuation from a price move alone.",
            "alternative": "Price movement alone produces the same exposure.",
        }
    return [
        {**rows[item.score.opportunity_id], "rank": item.rank, "rationale": item.reason}
        for item in rank_opportunities(scores)
    ]


def decision_context(ranking):
    return [
        [
            row["topic"],
            row["action"],
            row["reason"],
            len(row["counterexamples"]),
            len(row["matches"]),
        ]
        for row in ranking
    ]


def claim_context(ranking, symbol):
    row = next(r for r in ranking if r["topic"] == "TOPIC-" + symbol)
    return {k: row[k] for k in ("action", "pattern", "matches", "counterexamples")}


def _dependencies(nodes):
    return sorted(
        {n[1] for n in nodes if n[0] == "field" and len(n) == 2 and isinstance(n[1], str)}
    )


def _examples(formula):
    """Describe primitive contracts as data only. Never evaluate a proposed expression."""
    match formula:
        case ["median", ["field", str(field)], int(size)] if (
            type(size) is int and 1 <= size <= MAX_WINDOW
        ):
            # Each additional symmetric pair leaves the hand-calculated median unchanged.
            sample = [9, 13] * (size // 2) + [11] * (size % 2)
            return (
                {"inputs": {field: sample}, "expected": 11},
                {"inputs": {field: sample[:-1]}, "reject_reason": "INSUFFICIENT_HISTORY"},
            )
        case ["abs", ["sub", ["field", str(field)], ["int", int(offset)]]] if (
            type(offset) is int and -MAX_INT <= offset <= MAX_INT
        ):
            return (
                {
                    "inputs": {field: offset - 2 if offset > 2 else 4},
                    "expected": 2 if offset > 2 else 4 - offset,
                },
                {"inputs": {field: None}, "reject_reason": "MISSING_INPUT"},
            )
        case ["abs", ["field", str(field)]]:
            return (
                {"inputs": {field: 7}, "expected": 7},
                {"inputs": {field: None}, "reject_reason": "MISSING_INPUT"},
            )
        case _:
            return None, None


def capability(call, hypothesis, cutoff, *, legacy=False):
    """Capture only a declarative request. No dynamic registration or evaluation."""
    if not call or call["error_code"] != "UNKNOWN_OPERATOR":
        return None
    tree = json.loads(call["raw"])

    def walk(node):
        if isinstance(node, list) and node:
            if isinstance(node[0], str):
                yield node
            for child in node[1:]:
                yield from walk(child)

    nodes = [n for key in ("entry", "exit") for n in walk(tree.get(key))]
    unknown = next(n for n in nodes if n[0] not in DEFAULT_REGISTRY.names())
    application = {
        "operator": unknown[0],
        "status": "REQUEST_ONLY",
        "formula": unknown,
        "inputs": _dependencies(nodes if legacy else walk(unknown)),
        "economic_explanation": hypothesis["mechanism"],
        "visible_at": cutoff,
        "limits": "Only typed, bounded past observations. No I/O or side effects.",
        "failure_condition": hypothesis["falsifier"],
    }
    if legacy:
        return dict(
            application,
            positive_test="Check a complete lagged window against a hand calculated value and unit.",
            negative_test="Reject future offsets, missing sessions and insufficient history.",
        )
    positive, negative = _examples(unknown)
    return dict(
        application,
        strategy_inputs=_dependencies(nodes),
        examples_status="DEFINED" if positive else "NEEDS_SPECIFICATION",
        positive_test=positive,
        negative_test=negative,
    )


def legacy_usage_unknown(archive):
    """v6 collapsed lookup errors and proven pre-send denials into one state."""
    return archive.get("schema") == LEGACY_SCHEMA or (
        archive.get("schema") == PREVIOUS_SCHEMA
        and any(
            c["error_code"] == "CALL_REJECTED" and c["usage"]["state"] == "NOT_SENT"
            for c in archive["role_calls"]
        )
    )


def _usage(archive):
    if archive["schema"] in (PREVIOUS_SCHEMA, SCHEMA):
        return opportunity_usage.usage_stats(archive)
    # Reproduce only the original v5 summary. Sender receipts are unavailable.
    calls = archive["role_calls"]
    settled = [c for c in calls if c["status"] == "SETTLED"]
    reservations = []
    for call in calls:
        req = RoleRequestV2(
            archive["mission_id"],
            archive["round_no"],
            call["task_id"],
            call["call_id"],
            AgentId(call["role"]),
            tuple(call["refs"]),
            call["context"],
        )
        reservations.append(role_reservation(messages_for(req))[1])
    local_denial = any(
        n["summary"]
        in (
            "BUDGET_EXHAUSTED:model call limit exhausted",
            "BUDGET_EXHAUSTED:token budget exhausted",
        )
        for n in archive["nodes"]
    )
    return {
        "requests": len(calls),
        "local_denials": int(local_denial),
        "calls": len(calls) - int(local_denial),
        "settled": len(settled),
        "rejected_calls": len(calls) - len(settled) - int(local_denial),
        "reserved_units": sum(reservations[:-1] if local_denial else reservations),
        "tokens": sum(c["input_tokens"] + c["output_tokens"] for c in settled),
        "cost_minor": sum(c["cost_minor"] for c in calls),
        "source": archive["model_source"],
    }


def stats(archive, exploration):
    screen = exploration["screening"]
    ranking = exploration["ranking"]
    comparison = exploration["comparison"]
    decision = archive.get("decision") or {}
    codes = Counter()
    if screen:
        codes.update(
            row["reason"] for row in screen["symbols"].values() if row["reason"] != "SELECTED"
        )
    codes.update(r["code"] for r in decision.get("rejected_reasons", {}).values())
    reason = archive["reason"]
    if reason.startswith("A00_"):
        reason = (
            ranking[0]["reason"]
            if reason == "A00_NO_OP" and all(r["reason"] for r in ranking)
            else "VOLUNTARY_ABSTENTION"
        )
    rejected = archive["terminal_status"] != "BACKTESTED"
    if rejected:
        codes[reason] += 1
    paired = bool(comparison and not comparison.get("duplicate"))
    prior = comparison["structure_source"] if paired else None
    retest = bool(
        paired
        and prior
        and prior["logic_key"] == comparison["logic_key"]
        and prior["evidence_digest"] != archive["lineage_binding"]["evidence_digest"]
    )
    new = bool(paired and comparison["novel_logic"])
    revision_runs = 2 if archive["revision_probe"] is not None else 0
    trial = int(archive["evaluation"] is not None or "failed_write" in archive["nodes"][6])
    pool = len(exploration["pool"])
    selected = len(screen["selected"]) if screen else 0
    return {
        "pool": pool,
        "nominated": selected,
        "not_nominated": pool - selected,
        "authorized": pool,
        "eligible": screen["coverage"]["eligible_count"] if screen else 0,
        "excluded": screen["coverage"]["excluded_count"] if screen else 0,
        "decision_action": decision.get("action"),
        "comparison_reason": comparison.get("reason") if paired else None,
        "declined": len(decision.get("rejected_reasons", {})),
        "reasons": dict(codes),
        "failed_rounds": int(archive["terminal_status"] == "FAILED"),
        "rounds": 1,
        "stop_reason": reason if rejected else None,
        "new_logic": int(new),
        "retests": int(retest),
        "retest_reason": "NEW_TRAINING_EVIDENCE" if retest else None,
        "paired_runs": 2 * int(paired),
        "revision_runs": revision_runs,
        "oos_trials": trial,
        "compute_runs": 2 * int(paired) + revision_runs + trial,
        **_usage(archive),
    }


def validate_prior(item, scope, symbol, cutoff, *, legacy=False):
    record = dict(item)
    checksum = record.pop("digest")
    if not legacy and (
        type(record.get("effective_holding")) is not int
        or not 1 <= record["effective_holding"] <= MAX_HELD_SESSIONS
    ):
        raise ValueError("invalid training holding constraint")
    if (
        set(record)
        != {
            *(() if legacy else ("effective_holding",)),
            "scope",
            "symbol",
            "cutoff",
            "logic_key",
            "structure_key",
            "evidence_digest",
            "execution_id",
            "signature",
            "pattern",
            "result",
            "priority",
            "comparison_digest",
        }
        or (
            record["priority"] is not None
            and (type(record["priority"]) not in (float, int) or not 0.5 <= record["priority"] <= 1)
        )
        or record["result"]
        not in (
            "INSUFFICIENT_HISTORY",
            "FACTOR_FAILED",
            "EXACT_DUPLICATE",
            "NEW_LOGIC",
            "RETEST",
            "BEHAVIOR_SIMILAR",
            "PARAMETER_ONLY",
        )
        or len(record["pattern"]) != 2
        or any(op not in ("gt", "lt", "flat") for op in record["pattern"])
        or not 3 <= len(record["signature"]) <= 24
        or any(
            len(row) != 5
            or any(type(v) is not bool for v in row[:3])
            or any(type(v) is not int or v < 0 for v in row[3:])
            for row in record["signature"]
        )
        or digest(record) != checksum
        or record["symbol"] != symbol
        or record["scope"] != scope
        or datetime.fromisoformat(record["cutoff"]) > cutoff
        or not all(
            re.fullmatch("[0-9a-f]{64}", record[k])
            for k in (
                "evidence_digest",
                "execution_id",
                "logic_key",
                "structure_key",
                "comparison_digest",
            )
        )
    ):
        raise ValueError("invalid prior training observation")


def scan_context(screen):
    return {symbol: screen["symbols"][symbol]["features"] for symbol in screen["selected"]}


def pool_digest(ref, digests, search):
    body = {"pool_ref": ref, "data_digests": digests}
    if search is not None:
        body["exploration"] = {
            k: search[k] for k in ("pool", "screening", "history", "spent_before")
        }
    return digest(body)


def required_compute(archive, calls):
    revising = calls["A00"]["context"].get("parent_reason") == "BACKTEST_LOSS"
    return archive["exploration"]["spent_before"] + 3 + (2 if revising else 0)


def _equal(actual, expected, name):
    if digest(actual) != digest(expected):
        raise ValueError(f"frozen exploration {name} mismatch")


def strategy_summary(label, comparison):
    # Keep the model response digest independent of the host's paired experiment.
    return f"{label}:comparison={digest(comparison)}" if comparison is not None else label


def _known_receipts(archive, parent, scope_id):
    """A training identity can have only one conclusion in the frozen evidence graph."""
    x = archive["exploration"]
    comparison = x["comparison"] or {}
    records = []
    searches = (x, parent["exploration"]) if parent else (x,)
    for search in searches:
        records.extend(search["history"].values())
        trial = search["comparison"] or {}
        for key in ("source", "structure_source"):
            if trial.get(key):
                records.append(trial[key])
        if trial.get("peer"):
            records.append(trial["peer"]["source"])
    if parent and parent["exploration"]["stats"]["paired_runs"]:
        if parent["schema"] in (PREVIOUS_SCHEMA, SCHEMA):
            _equal(parent["exploration"]["training_receipt"]["state"], "COMMITTED", "parent trial")
        previous = parent["exploration"]
        call = next(c for c in parent["role_calls"] if c["role"] == "A02")
        symbol = call["context"]["symbol"]
        owner = parent["lineage_binding"]
        row = _training_receipt(
            scope_id,
            symbol,
            parent["window"]["cutoff"],
            owner["evidence_digest"],
            owner["execution_id"],
            call["context"]["search"]["pattern"],
            previous["comparison"],
        )
        records.append({**row, "digest": digest(row)})
    seen = {}
    for record in records:
        for key in (
            ("execution", record["execution_id"]),
            ("trial", record["logic_key"], record["evidence_digest"]),
        ):
            _equal(record, seen.setdefault(key, record), "inconsistent training receipt")
    if comparison and not comparison.get("duplicate"):
        # A known parent or an authorized historical record is evidence even when
        # that instrument fell below the current nomination ceiling.
        shape = comparison["structure_key"]
        if archive["schema"] in (PREVIOUS_SCHEMA, SCHEMA):
            for row in records:
                _check_identity(
                    row, comparison["logic_key"], shape, comparison["effective_holding"]
                )
        matches = [r for r in records if r["structure_key"] == shape]
        ref = comparison["structure_source"]
        if matches and not ref:
            raise ValueError("missing authorized structure")
        if ref:
            exact = [r for r in matches if r["logic_key"] == comparison["logic_key"]]
            if exact and ref["logic_key"] != comparison["logic_key"]:
                raise ValueError("omitted prior execution of identical logic")
            if any(r["cutoff"] > ref["cutoff"] for r in (exact or matches)):
                raise ValueError("stale structure source")


def verify_exploration(archive, parent, scope):
    """Rebuild every derived value from the training manifests, even on early stops."""
    from poc.research.frozen_round_checks import _project
    from poc.research.hypothesis_contract import nominated_opportunities
    from poc.research.lab_stock_scan import verify_screening

    x = archive["exploration"]
    legacy = archive["schema"] == LEGACY_SCHEMA
    if set(x) != {
        *(() if legacy else ("training_receipt",)),
        "pool",
        "screening",
        "ranking",
        "prior",
        "history",
        "comparison",
        "capability_request",
        "stats",
        "spent_before",
    }:
        raise ValueError("invalid exploration fields")
    calls = {c["role"]: c for c in archive["role_calls"]}
    nodes = {n["key"]: n for n in archive["nodes"]}
    days = tuple(datetime.fromisoformat(day) for day in archive["window"]["train"])
    cap = archive["limits"]["max_compute_runs"]
    spent = x["spent_before"]
    if type(spent) is not int or spent < 0 or (archive["round_no"] == 1 and spent):
        raise ValueError("invalid cumulative compute")
    if parent is not None:
        previous = parent["exploration"]
        _equal(archive["schema"], parent["schema"], "parent schema")
        _equal(x["pool"], previous["pool"], "parent pool")
        _equal(spent, previous["stats"]["compute_runs"], "previous cost")
        if previous["capability_request"]:
            raise ValueError("unexpected retry after missing capability")
    if (
        not 0 < len(x["pool"]) <= 16
        or sorted(set(x["pool"])) != x["pool"]
        or not all(re.fullmatch("[0-9]{6}", symbol) for symbol in x["pool"])
    ):
        raise ValueError("invalid authorized pool")
    screen = x["screening"]
    scope_id = scope_key(
        archive["pool_ref"],
        archive["execution_ref"],
        archive["evaluation_scope_ref"],
        legacy=legacy,
    )
    candidates = []
    if nodes["pool"]["state"] == "SUCCEEDED":
        scan = verify_screening(
            screen,
            sessions=days,
            as_of=days[-1],
            top_k=min(3, archive["limits"]["candidate_count"]),
        )
        _equal(screen["pool"], x["pool"], "pool")
        candidates = scan.candidates
        if bool(candidates) == bool(nodes["pool"]["terminal_reason"]):
            raise ValueError("invalid pool result")
    elif screen is not None:
        raise ValueError("unexpected failed scan")
    pool = {"TOPIC-" + c.symbol: c.data_digest for c in candidates}
    _equal(archive["pool_digests"], pool or None, "pool digests")
    if candidates:
        _equal(nodes["pool"]["summary"], f"POOL_AVAILABLE:{len(candidates)}", "pool count")
    if archive["opportunity"]:
        _equal(nodes["opportunity"]["summary"], f"OPPORTUNITIES:{len(candidates)}", "offer count")
    decision = archive["decision"]
    if archive["selected_opportunity_id"]:
        _equal(
            nodes["decision"]["summary"],
            f"DECISION:{decision['action']}:{decision['selected_ref']}",
            "selection",
        )
    if archive["hypothesis_key"] and not nodes["hypothesis"]["terminal_reason"]:
        _equal(
            nodes["hypothesis"]["summary"],
            f"HYPOTHESIS:{archive['hypothesis_key'][:12]}",
            "hypothesis",
        )
    if archive["protocol"]:
        _equal(
            nodes["split"]["summary"],
            "PROTOCOL_FROZEN:" + archive["protocol"]["protocol_id"],
            "protocol summary",
        )
    if nodes["strategy"]["state"] == "SUCCEEDED" and not nodes["strategy"]["terminal_reason"]:
        label = "STRATEGY_SPEC_V2:" + nodes["strategy"]["result_digest"][:12]
        _equal(
            nodes["strategy"]["summary"],
            strategy_summary(label, x["comparison"]),
            "strategy summary",
        )
    for symbol, prior in x["history"].items():
        if "TOPIC-" + symbol not in pool:
            raise ValueError("foreign training history")
        validate_prior(prior, scope_id, symbol, days[-1], legacy=legacy)
        if prior["execution_id"] == (archive["lineage_binding"] or {}).get("execution_id"):
            raise ValueError("self-referential training history")
    ranking = []
    bars = {}
    if "A01" in calls:
        discovery = calls["A01"]
        context = discovery["context"]
        expected = [
            {
                "topic_ref": "TOPIC-" + c.symbol,
                "symbol": c.symbol,
                "snapshot_refs": list(c.snapshot_refs[-3:]),
                "close_change": str(c.close_change),
                "volume_change": str(c.volume_change),
            }
            for c in candidates
        ]
        _equal(context["candidates"], expected, "nominations")
        _equal(context["search"], scan_context(screen), "scan context")
        if "A00" in calls:
            nominations = nominated_opportunities(
                discovery["decision"],
                candidates=expected,
                allowed_refs=tuple(discovery["refs"]),
                pool_ref=archive["pool_ref"],
                decision_time=context["decision_time"],
            )
            bars = {
                c.symbol: _project(
                    screen["symbols"][c.symbol]["manifests"], c.symbol, c.snapshot_refs, days
                )
                for c in candidates
            }
            ranking = rank_topics(nominations, screen, bars, x["history"])
            _equal(calls["A00"]["context"]["search"], decision_context(ranking), "decision request")
    _equal(x["ranking"], ranking, "ranking")
    prior = None
    if archive["selected_opportunity_id"]:
        symbol = next(
            row["symbol"]
            for row in calls["A00"]["context"]["opportunities"]
            if row["opportunity_id"] == archive["selected_opportunity_id"]
        )
        prior = x["history"].get(symbol)
        if "A02" in calls:
            _equal(calls["A02"]["context"]["search"], claim_context(ranking, symbol), "claim")
        if archive["protocol"]:
            _equal(
                archive["protocol"]["snapshot_ids"],
                sorted(screen["symbols"][symbol]["snapshot_refs"]),
                "protocol",
            )
    _equal(x["prior"], prior, "prior")
    proposal = calls.get("A04")
    if proposal and (
        proposal["context"]["explore"] is not True or required_compute(archive, calls) > cap
    ):
        raise ValueError("invalid comparison budget")
    _equal(
        x["capability_request"],
        capability(proposal, archive["hypothesis"], days[-1].isoformat(), legacy=legacy),
        "capability",
    )
    attempted = nodes["strategy"]["state"] == "SUCCEEDED" or "failed_write" in nodes["strategy"]
    reason = archive["reason"]
    failure = nodes["strategy"].get("failed_write", {}).get("stage")
    receipt = None
    if attempted and reason != "INEFFECTIVE_REVISION" and failure != "TRAINING_PREPARE":
        spec = proposal["decision"]
        comparison = x["comparison"]
        if reason == "DUPLICATE_LOGIC":
            expected = {
                "duplicate": True,
                "logic_key": logic_key(spec)
                if legacy
                else logic_key(spec, hypothesis=archive["hypothesis"], scope=scope),
                "evidence_digest": pool["TOPIC-" + symbol],
            }
            source = comparison["source"]
            validate_prior(source, scope_id, symbol, days[-1], legacy=legacy)
            if source["execution_id"] == archive["lineage_binding"]["execution_id"]:
                raise ValueError("self-referential duplicate")
            if not legacy:
                _equal(source["structure_key"], structure_key(spec), "duplicate structure")
                _equal(
                    source["effective_holding"],
                    training_holding(spec, archive["hypothesis"], scope),
                    "duplicate cap",
                )
            for k in ("logic_key", "evidence_digest"):
                _equal(source[k], expected[k], "duplicate source")
            expected["source"] = source
            _equal(comparison, expected, "duplicate")
        else:
            expected = compare_training(
                spec, ablation(spec), archive["hypothesis"], bars[symbol], scope, legacy=legacy
            )
            peer = comparison["peer"]
            structure = comparison["structure_source"]
            peers = [peer["source"]] if peer else []
            for source in peers + ([structure] if structure else []):
                if source["symbol"] not in x["pool"]:
                    raise ValueError("unapproved training predecessor")
                validate_prior(source, scope_id, source["symbol"], days[-1], legacy=legacy)
                if source["execution_id"] == archive["lineage_binding"]["execution_id"]:
                    raise ValueError("circular comparison")
            if peer:
                _equal(peer["source"]["symbol"], symbol, "peer instrument")
                _equal(peer["source"]["evidence_digest"], pool["TOPIC-" + symbol], "peer evidence")
                if peer["source"]["logic_key"] == expected["logic_key"]:
                    raise ValueError("duplicate trial as peer")
            if structure:
                _equal(structure["structure_key"], expected["structure_key"], "structure")
            if prior and prior["evidence_digest"] == pool["TOPIC-" + symbol]:
                if prior["logic_key"] == expected["logic_key"]:
                    raise ValueError("unblocked duplicate")
                available = _match(expected, prior)
                if available and not peer:
                    raise ValueError("missing peer")
                if available and max(
                    available["behavior_similarity"], available["signal_similarity"]
                ) > max(peer["behavior_similarity"], peer["signal_similarity"]):
                    raise ValueError("ignored closer peer")
            _grade(expected, peers, structure)
            _equal(comparison, expected, "training comparison")
            if not legacy:
                record = _training_receipt(
                    scope_id,
                    symbol,
                    days[-1].isoformat(),
                    pool["TOPIC-" + symbol],
                    archive["lineage_binding"]["execution_id"],
                    observations(bars[symbol])["pattern"],
                    expected,
                )
                receipt = {
                    "state": "WRITE_FAILED" if failure == "TRAINING_RECEIPT" else "COMMITTED",
                    "digest": digest(record),
                }
            if (
                failure != "TRAINING_RECEIPT"
                and (reason in STOP or expected["reason"] in STOP)
                and reason != expected["reason"]
            ):
                raise ValueError("invalid comparison disposition")
    else:
        _equal(x["comparison"], None, "unexpected comparison")
    if not legacy:
        _equal(x["training_receipt"], receipt, "training receipt")
    _known_receipts(archive, parent, scope_id)
    _equal(x["stats"], stats(archive, x), "accounting")
    if spent + x["stats"]["compute_runs"] > cap:
        raise ValueError("training budget exceeded")
