"""Versioned pure semantics for LAB feedback (V3.3 T01).

Same OOS result -> same derived causes and allowed actions whether the evaluation came
through the legacy attempt summarizer or the enhanced stock evaluation. Safety always
outranks research choices; a failure below one threshold is never blanket-labelled a loss.
"""

from fractions import Fraction

FEEDBACK_SCHEMA = "FeedbackV2"
FEEDBACK_VERSION = "1"

SAFETY_CAUSES = ("SAFETY_OR_AUTH_BLOCK",)
SAFETY_CODES = frozenset({"STOP", "PERMISSION_REVOKED", "BLIND_DOMAIN_VIOLATION", "COST_UNKNOWN"})
VETO_CODES = frozenset({"VETO", "RISK_LIMIT", "DRAWDOWN_HARD_LINE", "DRAWDOWN_ABOVE_PLACEHOLDER"})
EVIDENCE_CODES = frozenset({"INVALID_EVIDENCE", "EVIDENCE_MISSING_OR_INVALID", "UNMAPPED_CAUSE"})
SAMPLE_CODES = frozenset(
    {
        "TRADE_COUNT_HARD_LINE",
        "TOO_FEW_COMPLETED_TRADES",
        "TRAINING_DIAGNOSTIC_FAILED",
        "ROLLING_VALIDATION_FAILED",
        "ATTEMPT_LIMIT_EXCEEDED",
    }
)
CASH_CODES = frozenset({"CASH_BASELINE_NOT_EXCEEDED", "BELOW_OR_EQUAL_CASH"})
RETURN_LINE = "RETURN_HARD_LINE"
TARGET_CODES = frozenset({"RETURN_BELOW_PLACEHOLDER", "BELOW_TARGET"})
RESEARCH_CODES = frozenset({"COST_SENSITIVE", "DATA_INVALID", "NO_NEW_EVIDENCE"})
KNOWN_CODES = (
    SAFETY_CODES
    | VETO_CODES
    | EVIDENCE_CODES
    | SAMPLE_CODES
    | CASH_CODES
    | {RETURN_LINE}
    | TARGET_CODES
    | RESEARCH_CODES
)

CAUSES = (
    "SAFETY_OR_AUTH_BLOCK",
    "VETO",
    "RISK_LIMIT",
    "INVALID_EVIDENCE",
    "UNMAPPED_CAUSE",
    "NO_FILL",
    "INSUFFICIENT_SAMPLE",
    "BELOW_OR_EQUAL_CASH",
    "BELOW_TARGET",
    "COST_SENSITIVE",
    "DATA_INVALID",
    "NO_NEW_EVIDENCE",
)

SAFETY_ACTIONS = ("STOP_NEW_SIDE_EFFECTS", "MANUAL_REVIEW", "NO_MODEL_RETRY")
EVIDENCE_ACTIONS = ("PRESERVE_RAW", "PAUSE_DEPENDENT_RESEARCH")
VETO_ACTIONS = ("REJECT_CANDIDATE", "STOP_PROJECT_BY_POLICY")
NO_FILL_ACTIONS = ("KEEP_COST_AND_ZERO_FILL_FACT", "NO_OP", "DIAGNOSE_LIQUIDITY")
INSUFFICIENT_ACTIONS = ("KEEP_MARK_TO_MARKET", "NO_FALSIFICATION_CLAIM")
BELOW_CASH_ACTIONS = ("SELECT_NEW_OPPORTUNITY", "NO_OP")
BELOW_TARGET_ACTIONS = ("RECORD_ONLY",)
COST_ACTIONS = ("CONSIDER_LOWER_TURNOVER", "WAIT_NEW_DATA")
DATA_ACTIONS = ("ISOLATE_DATA", "WAIT_NEW_DATA")
NO_NEW_EVIDENCE_ACTIONS = ("WAIT_NEW_DATA", "STOP")

_ACTION_ORDER = (
    *SAFETY_ACTIONS,
    *EVIDENCE_ACTIONS,
    *VETO_ACTIONS,
    *INSUFFICIENT_ACTIONS,
    *NO_FILL_ACTIONS,
    *BELOW_CASH_ACTIONS,
    *BELOW_TARGET_ACTIONS,
    *COST_ACTIONS,
    *DATA_ACTIONS,
    *NO_NEW_EVIDENCE_ACTIONS,
)


def _dedupe(values: list[str]) -> list[str]:
    seen: list[str] = []
    for value in values:
        if value not in seen:
            seen.append(value)
    return seen


_CAUSE_ACTIONS = {
    "SAFETY_OR_AUTH_BLOCK": SAFETY_ACTIONS,
    "VETO": VETO_ACTIONS,
    "RISK_LIMIT": VETO_ACTIONS,
    "INVALID_EVIDENCE": EVIDENCE_ACTIONS,
    "UNMAPPED_CAUSE": EVIDENCE_ACTIONS,
    "NO_FILL": NO_FILL_ACTIONS,
    "INSUFFICIENT_SAMPLE": INSUFFICIENT_ACTIONS,
    "BELOW_OR_EQUAL_CASH": BELOW_CASH_ACTIONS,
    "BELOW_TARGET": BELOW_TARGET_ACTIONS,
    "COST_SENSITIVE": COST_ACTIONS,
    "DATA_INVALID": DATA_ACTIONS,
    "NO_NEW_EVIDENCE": NO_NEW_EVIDENCE_ACTIONS,
}


_HARD_BLOCK_CAUSES = frozenset(
    {
        "SAFETY_OR_AUTH_BLOCK",
        "VETO",
        "RISK_LIMIT",
        "INVALID_EVIDENCE",
        "UNMAPPED_CAUSE",
        "DATA_INVALID",
        "NO_NEW_EVIDENCE",
    }
)
_HARD_BLOCK_ACTIONS = frozenset(
    {
        "STOP_NEW_SIDE_EFFECTS",
        "NO_MODEL_RETRY",
        "REJECT_CANDIDATE",
        "PAUSE_DEPENDENT_RESEARCH",
        "STOP_PROJECT_BY_POLICY",
        "STOP",
    }
)


def feedback_blocks_selection(semantics: dict) -> bool:
    """Hard policy block, independent of any model's proposed action.

    Sample insufficiency is not a hard safety veto; callers still need explicit
    selection permission except for the separately scoped legacy routing fixture.
    """
    if not isinstance(semantics, dict):
        return True
    causes, actions = semantics.get("causes"), semantics.get("allowed_actions")
    if (
        not isinstance(causes, list)
        or not isinstance(actions, list)
        or any(not isinstance(item, str) for item in causes + actions)
    ):
        return True
    return bool(
        _HARD_BLOCK_CAUSES.intersection(causes) or _HARD_BLOCK_ACTIONS.intersection(actions)
    )


def _fraction(value: object) -> Fraction | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Fraction):
        return value
    try:
        return Fraction(str(value))
    except (ValueError, ZeroDivisionError):
        return None


def _int(value: object) -> int | None:
    return value if type(value) is int else None


def legacy_codes(evaluation: dict | None) -> list[str]:
    """Return the legacy failure codes an archive or enhanced evaluation exposes."""
    if not isinstance(evaluation, dict):
        return []
    enhanced = evaluation.get("stock_evaluation")
    if isinstance(enhanced, dict) and isinstance(enhanced.get("failure_codes"), list):
        return [str(code) for code in enhanced["failure_codes"]]
    codes = evaluation.get("failure_codes")
    return [str(code) for code in codes] if isinstance(codes, list) else []


def normalize_feedback(
    evaluation: dict | None,
    raw_codes: list[str],
    evidence_state: str,
    *,
    context: dict | None = None,
) -> dict:
    """Pure adapter: versioned FeedbackV2 from an archive evaluation.

    evidence_state is VALID / MISSING / INVALID. Contradictory legacy codes versus
    measured values raise ValueError rather than being silently accepted.
    context may carry source_digest, terminal_status, evidence_refs, eligible_after.
    source_digest/evidence_refs accept bounded archive references as well as raw digests;
    the archive digest itself stays in the outer feedback envelope.
    """
    if not isinstance(raw_codes, (list, tuple)):
        raise TypeError("raw_codes must be a list")
    if evidence_state not in ("VALID", "MISSING", "INVALID"):
        raise ValueError("unknown evidence state")
    raw = [str(code) for code in raw_codes]
    evidence = evaluation if isinstance(evaluation, dict) else {}
    oos = evidence.get("oos") if isinstance(evidence.get("oos"), dict) else {}
    context = context or {}
    net = _fraction(oos.get("net_return"))
    cash = Fraction(0)
    fills = _int(oos.get("fills"))
    completed = _int(oos.get("completed_trades"))
    if completed is None and isinstance(oos.get("rows"), list):
        completed = sum(1 for row in oos["rows"] if row.get("fill_units", 0) < 0)

    # Native enhanced RETURN_HARD_LINE includes a positive return below its frozen
    # target. Without the native evaluation's matching code it is not evidence of
    # that threshold breach, and the historical contradiction check still applies.
    enhanced = evidence.get("stock_evaluation")
    native_return_line = (
        isinstance(enhanced, dict)
        and enhanced.get("threshold_status") == "PROVISIONAL"
        and RETURN_LINE in legacy_codes(evidence)
    )
    contradiction = None
    if net is not None:
        if net > cash and (
            any(code in CASH_CODES for code in raw)
            or (RETURN_LINE in raw and not native_return_line)
        ):
            contradiction = "cash-baseline failure code contradicts measured return"
        elif "BELOW_TARGET" in raw and net <= cash:
            contradiction = "below-target code contradicts measured return"
        elif net > cash and ("BELOW_TARGET" in raw or RETURN_LINE in raw) and fills == 0:
            contradiction = "below-target code contradicts zero fills"
    if contradiction:
        if not (SAFETY_CODES | VETO_CODES).intersection(raw):
            raise ValueError(contradiction)
        # Do not let bad research evidence suppress an independent safety veto.
        evidence_state = "INVALID"

    unknown = [code for code in raw if code not in KNOWN_CODES]
    measured = net is not None and fills is not None and completed is not None
    invalid = evidence_state == "INVALID" or not measured or bool(EVIDENCE_CODES.intersection(raw))

    found: set[str] = set()
    for code in raw:
        if code in SAFETY_CODES:
            found.add("SAFETY_OR_AUTH_BLOCK")
        elif code in ("VETO",):
            found.add("VETO")
        elif code in ("RISK_LIMIT", "DRAWDOWN_HARD_LINE", "DRAWDOWN_ABOVE_PLACEHOLDER"):
            found.add("RISK_LIMIT")
    if evidence_state == "MISSING" or invalid:
        found.add("INVALID_EVIDENCE")
    if unknown:
        found.add("UNMAPPED_CAUSE")
    if measured and evidence_state == "VALID":
        # Real evaluator sample facts (including rolling/diagnostic failures) outrank
        # a measured loss; incomplete evidence cannot substantiate falsification.
        sample = enhanced.get("sample_sufficiency") if isinstance(enhanced, dict) else None
        insufficient = bool(SAMPLE_CODES.intersection(raw)) or (
            isinstance(sample, dict) and sample.get("status") == "INSUFFICIENT"
        )
        if fills == 0:
            found.add("NO_FILL")
        elif completed == 0 or insufficient:
            found.add("INSUFFICIENT_SAMPLE")
        elif net <= cash:
            found.add("BELOW_OR_EQUAL_CASH")
        if insufficient:
            found.add("INSUFFICIENT_SAMPLE")
        if net > cash and (
            TARGET_CODES.intersection(raw) or (native_return_line and RETURN_LINE in raw)
        ):
            found.add("BELOW_TARGET")
        for code in raw:
            if code in RESEARCH_CODES:
                found.add(
                    {
                        "COST_SENSITIVE": "COST_SENSITIVE",
                        "DATA_INVALID": "DATA_INVALID",
                        "NO_NEW_EVIDENCE": "NO_NEW_EVIDENCE",
                    }[code]
                )
    ordered = [cause for cause in CAUSES if cause in found]
    if not ordered and (raw or not measured or net <= cash):
        ordered = ["UNMAPPED_CAUSE"]

    allowed_set = {action for cause in ordered for action in _CAUSE_ACTIONS[cause]}
    if not ordered:
        allowed_set.update(BELOW_TARGET_ACTIONS)  # Valid positive result with no failure.
    if _HARD_BLOCK_CAUSES.intersection(ordered):
        # Keep independently applicable safety/evidence actions, never research actions.
        allowed_set = {
            action
            for cause in ordered
            if cause in _HARD_BLOCK_CAUSES
            for action in _CAUSE_ACTIONS[cause]
        } | (allowed_set & set(INSUFFICIENT_ACTIONS))
    elif "INSUFFICIENT_SAMPLE" in ordered:
        allowed_set.discard("SELECT_NEW_OPPORTUNITY")
    allowed = [action for action in _ACTION_ORDER if action in allowed_set]
    allowed = _dedupe(allowed)

    stop_reason = _stop_reason(
        ordered, evidence_state, fills, completed, net is not None and net <= cash
    )

    source = oos.get("source_digest") or context.get("source_digest")
    refs = list(oos.get("evidence_refs") or context.get("evidence_refs") or [])[:1]
    return {
        "schema": FEEDBACK_SCHEMA,
        "version": FEEDBACK_VERSION,
        "source_digest": source,
        "terminal_status": oos.get("terminal_status") or context.get("terminal_status"),
        "raw_codes": raw,
        "causes": ordered,
        "sufficiency": evidence_state.lower(),
        "net_return": str(net) if net is not None else None,
        "cash_baseline": str(cash),
        "fill_count": fills,
        "completed_trades": completed,
        "allowed_actions": allowed,
        "stop_reason": stop_reason,
        "evidence_refs": refs,
        "eligible_after": oos.get("eligible_after", context.get("eligible_after")),
    }


def bounded_feedback(feedback: dict, limit: int = 1600) -> dict:
    """Return a JSON-safe copy of the model context that fits one bounded LAB prompt.

    The full versioned semantics stay in the archive; the model-facing copy keeps the
    decision-relevant fields and drops the redundant digest/evidence strings only when
    the encoded payload would exceed the gateway's fixed 1600-byte bound.
    """
    import json

    payload = json.loads(json.dumps(feedback))
    encoded = json.dumps(payload, separators=(",", ":"))
    if len(encoded) <= limit:
        return payload
    semantics = payload.get("failure_semantics")
    if isinstance(semantics, dict):
        for key in ("source_digest", "evidence_refs", "eligible_after"):
            semantics.pop(key, None)
        payload["archive_digest"] = payload.get("archive_digest", "")[:12]
        payload["memory_ref"] = payload.get("memory_ref", "")[:12]
        payload["expires_at"] = payload.get("expires_at", "")[:19]
        payload["task_id"] = payload.get("task_id", "")[:12]
        payload["protocol_id"] = payload.get("protocol_id", "")[:12]
        oos = payload.get("oos")
        if isinstance(oos, dict):
            oos.pop("evidence_refs", None)
    encoded = json.dumps(payload, separators=(",", ":"))
    if len(encoded) > limit and isinstance(semantics, dict):
        # Second stage: the semantics duplicate measured OOS facts already in feedback.oos;
        # keep only the decision fields (schema, causes, actions, codes, stop reason).
        for key in (
            "net_return",
            "cash_baseline",
            "fill_count",
            "completed_trades",
            "sufficiency",
            "terminal_status",
            "version",
        ):
            semantics.pop(key, None)
        encoded = json.dumps(payload, separators=(",", ":"))
    if len(encoded) > limit:
        raise ValueError("LAB feedback cannot be bounded for the prompt")
    return payload


def bound_context(context: dict, limit: int = 1600) -> dict:
    """Bound one LAB model context (opportunities, feedback, new_data, ...) before invoke."""
    import json

    payload = json.loads(json.dumps(context))
    encoded = json.dumps(payload, separators=(",", ":"))
    if len(encoded) <= limit:
        return payload
    if isinstance(payload.get("feedback"), dict):
        payload["feedback"] = bounded_feedback(payload["feedback"], limit=min(limit, 1100))
        encoded = json.dumps(payload, separators=(",", ":"))
    new_data = payload.get("new_data")
    if len(encoded) > limit and isinstance(new_data, dict):
        # Per-candidate digests duplicate the archive's evidence refs; shorten them first.
        payload["new_data"] = {
            ref: (value[:12] if isinstance(value, str) else value)
            for ref, value in new_data.items()
        }
        encoded = json.dumps(payload, separators=(",", ":"))
    if len(encoded) > limit and isinstance(payload.get("opportunities"), dict):
        # Keep symbol and reason (the last two entries), drop redundant numeric deltas last.
        payload["opportunities"] = {
            ref: [values[0], values[-1]] for ref, values in payload["opportunities"].items()
        }
        encoded = json.dumps(payload, separators=(",", ":"))
    if len(encoded) > limit and isinstance(payload.get("opportunities"), dict):
        # Final stage: the reason (last entry) is the only signal the fixture routes on.
        payload["opportunities"] = {
            ref: [values[-1]] for ref, values in payload["opportunities"].items()
        }
        encoded = json.dumps(payload, separators=(",", ":"))
    if len(encoded) > limit:
        raise ValueError("LAB model context cannot be bounded")
    return payload


def _stop_reason(
    ordered: list[str], state: str, fills: int | None, completed: int | None, net_le_cash: bool
) -> str:
    for cause in ("SAFETY_OR_AUTH_BLOCK", "VETO", "RISK_LIMIT"):
        if cause in ordered:
            return cause + "_STOP"
    if state != "VALID" or "INVALID_EVIDENCE" in ordered:
        return "INVALID_EVIDENCE"
    if "UNMAPPED_CAUSE" in ordered:
        return "UNMAPPED_CAUSE"
    if fills == 0:
        return "NO_FILL"
    if completed == 0 or "INSUFFICIENT_SAMPLE" in ordered:
        return "INSUFFICIENT_SAMPLE"
    for cause in ("NO_NEW_EVIDENCE", "DATA_INVALID"):
        if cause in ordered:
            return cause
    if "BELOW_OR_EQUAL_CASH" in ordered and net_le_cash:
        return "BELOW_OR_EQUAL_CASH_ALLOWS_NEXT_SELECTION"
    if "BELOW_TARGET" in ordered:
        return "BELOW_TARGET"
    if "COST_SENSITIVE" in ordered:
        return "COST_SENSITIVE"
    return "OBSERVE_ONLY"
