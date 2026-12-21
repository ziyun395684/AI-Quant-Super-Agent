"""Persistent bound-approval ledger; mechanism-only PoC, not an audit boundary."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal
from uuid import uuid4

from sqlalchemy import Column, DateTime, MetaData, String, Table, insert, select, update
from sqlalchemy.engine import Connection, Engine

from poc.security.authz import Action, ServerAuthorizer

metadata = MetaData()
approval_records = Table(
    "bound_approval_records",
    metadata,
    Column("approval_id", String(32), primary_key=True),
    Column("requester", String(128), nullable=False),
    Column("binding_json", String(8192), nullable=False),
    Column("binding_hash", String(64), nullable=False),
    Column("approval_state", String(16), nullable=False),
    Column("decision_actor", String(128)),
    Column("decision_evidence", String(2048)),
    Column("decided_at", DateTime(timezone=True)),
    Column("execution_state", String(16), nullable=False),
    Column("execution_id", String(128)),
    Column("execution_evidence", String(2048)),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)

ApprovalState = Literal["PENDING", "APPROVED", "REJECTED", "DEFERRED", "EXPIRED"]
ExecutionState = Literal["NOT_STARTED", "RUNNING", "SUCCEEDED", "FAILED"]


class ApprovalError(RuntimeError):
    """Base error for fail-closed approval operations."""


class ApprovalNotFound(ApprovalError):
    pass


class ApprovalConflict(ApprovalError):
    pass


@dataclass(frozen=True, slots=True)
class ApprovalBinding:
    content: str
    target: str
    change_version: str
    budget_ceiling_minor: int
    expires_at: datetime

    def canonical_json(self) -> str:
        if not self.content.strip() or not self.target.strip() or not self.change_version.strip():
            raise ValueError("content, target and change version are required")
        if self.budget_ceiling_minor < 0:
            raise ValueError("budget ceiling must be non-negative")
        if self.expires_at.tzinfo is None or self.expires_at.utcoffset() is None:
            raise ValueError("expiry must be timezone-aware")
        return json.dumps(
            {
                "budget_ceiling_minor": self.budget_ceiling_minor,
                "change_version": self.change_version,
                "content": self.content,
                "expires_at": self.expires_at.astimezone(UTC).isoformat(timespec="microseconds"),
                "target": self.target,
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )

    def digest(self) -> str:
        return hashlib.sha256(self.canonical_json().encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class ApprovalSnapshot:
    approval_id: str
    requester: str
    binding_json: str
    binding_hash: str
    approval_state: ApprovalState
    decision_actor: str | None
    decision_evidence: str | None
    decided_at: datetime | None
    execution_state: ExecutionState
    execution_id: str | None
    execution_evidence: str | None
    updated_at: datetime


class BoundApprovalLedger:
    """SQL-backed ledger with an injected identity policy and trusted executor attestor."""

    def __init__(
        self,
        engine: Engine,
        authorizer: ServerAuthorizer,
        *,
        verify_execution_start: Callable[[str, str, str], bool],
        verify_execution_result: Callable[[str, str, bool, str], bool],
    ) -> None:
        self.engine = engine
        self._authorizer = authorizer
        self._verify_execution_start = verify_execution_start
        self._verify_execution_result = verify_execution_result

    def initialize(self) -> None:
        metadata.create_all(self.engine, tables=[approval_records])

    @staticmethod
    def _snapshot(row: object) -> ApprovalSnapshot:
        data = dict(row._mapping)  # type: ignore[attr-defined]
        return ApprovalSnapshot(**data)

    def get(self, approval_id: str) -> ApprovalSnapshot:
        with self.engine.connect() as conn:
            return self._get(conn, approval_id)

    def get_in_transaction(self, conn: Connection, approval_id: str) -> ApprovalSnapshot:
        if conn.engine is not self.engine or not conn.in_transaction():
            raise ApprovalError("approval read requires a transaction on its authority")
        return self._get(conn, approval_id, lock=True)

    def _get(self, conn: Connection, approval_id: str, *, lock: bool = False) -> ApprovalSnapshot:
        query = select(approval_records).where(approval_records.c.approval_id == approval_id)
        row = conn.execute(query.with_for_update() if lock else query).first()
        if row is None:
            raise ApprovalNotFound("approval request not found")
        return self._snapshot(row)

    def submit(
        self, credential: str | None, binding: ApprovalBinding, *, now: datetime | None = None
    ) -> ApprovalSnapshot:
        principal = self._authorizer.require(credential, Action.REQUEST_APPROVAL)
        moment = now or datetime.now(UTC)
        if moment.tzinfo is None or moment.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        canonical = binding.canonical_json()
        if binding.expires_at.astimezone(UTC) <= moment.astimezone(UTC):
            raise ValueError("approval expiry must be in the future")
        approval_id = uuid4().hex
        with self.engine.begin() as conn:
            conn.execute(
                insert(approval_records).values(
                    approval_id=approval_id,
                    requester=principal.subject_id,
                    binding_json=canonical,
                    binding_hash=hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
                    approval_state="PENDING",
                    decision_actor=None,
                    decision_evidence=None,
                    decided_at=None,
                    execution_state="NOT_STARTED",
                    execution_id=None,
                    execution_evidence=None,
                    updated_at=moment.astimezone(UTC).replace(tzinfo=None),
                )
            )
        return self.get(approval_id)

    def decide(
        self,
        credential: str | None,
        approval_id: str,
        *,
        decision: Literal["APPROVED", "REJECTED", "DEFERRED"],
        evidence: str,
        now: datetime | None = None,
    ) -> ApprovalSnapshot:
        principal = self._authorizer.require(credential, Action.APPROVE_AUTHORIZATION)
        if decision not in ("APPROVED", "REJECTED", "DEFERRED"):
            raise ValueError("unsupported approval decision")
        if not evidence.strip():
            raise ValueError("decision evidence is required")
        moment = now or datetime.now(UTC)
        with self.engine.begin() as conn:
            row = conn.execute(
                select(approval_records)
                .where(approval_records.c.approval_id == approval_id)
                .with_for_update()
            ).first()
            if row is None:
                raise ApprovalNotFound("approval request not found")
            item = self._snapshot(row)
            if item.approval_state != "PENDING":
                raise ApprovalConflict("approval request is no longer pending")
            binding = json.loads(item.binding_json)
            expiry = datetime.fromisoformat(binding["expires_at"])
            if expiry <= moment.astimezone(UTC):
                conn.execute(
                    update(approval_records)
                    .where(approval_records.c.approval_id == approval_id)
                    .values(
                        approval_state="EXPIRED",
                        updated_at=moment.astimezone(UTC).replace(tzinfo=None),
                    )
                )
                expired = True
            else:
                conn.execute(
                    update(approval_records)
                    .where(approval_records.c.approval_id == approval_id)
                    .values(
                        approval_state=decision,
                        decision_actor=principal.subject_id,
                        decision_evidence=evidence.strip(),
                        decided_at=moment.astimezone(UTC).replace(tzinfo=None),
                        updated_at=moment.astimezone(UTC).replace(tzinfo=None),
                    )
                )
                expired = False
        result = self.get(approval_id)
        if expired:
            raise ApprovalConflict("approval request expired before decision")
        return result

    def start_execution(
        self,
        approval_id: str,
        binding: ApprovalBinding,
        *,
        execution_id: str,
        attestation: str,
        now: datetime | None = None,
    ) -> ApprovalSnapshot:
        """Called only by a trusted host adapter after it verifies executor identity/prechecks."""
        if not execution_id.strip() or not attestation.strip():
            raise ValueError("execution id and trusted attestation are required")
        if not self._verify_execution_start(approval_id, execution_id.strip(), attestation.strip()):
            raise ApprovalConflict("trusted executor attestation rejected")
        moment = now or datetime.now(UTC)
        expired = False
        with self.engine.begin() as conn:
            row = conn.execute(
                select(approval_records)
                .where(approval_records.c.approval_id == approval_id)
                .with_for_update()
            ).first()
            if row is None:
                raise ApprovalNotFound("approval request not found")
            item = self._snapshot(row)
            if item.approval_state != "APPROVED" or item.execution_state != "NOT_STARTED":
                raise ApprovalConflict("approval is not executable")
            if item.binding_hash != binding.digest():
                raise ApprovalConflict("execution binding differs from approved snapshot")
            if datetime.fromisoformat(
                json.loads(item.binding_json)["expires_at"]
            ) <= moment.astimezone(UTC):
                conn.execute(
                    update(approval_records)
                    .where(approval_records.c.approval_id == approval_id)
                    .values(
                        approval_state="EXPIRED",
                        updated_at=moment.astimezone(UTC).replace(tzinfo=None),
                    )
                )
                expired = True
            else:
                conn.execute(
                    update(approval_records)
                    .where(approval_records.c.approval_id == approval_id)
                    .values(
                        execution_state="RUNNING",
                        execution_id=execution_id.strip(),
                        execution_evidence=attestation.strip(),
                        updated_at=moment.astimezone(UTC).replace(tzinfo=None),
                    )
                )
        if expired:
            raise ApprovalConflict("approval expired before execution")
        return self.get(approval_id)

    def finish_execution(
        self,
        approval_id: str,
        *,
        execution_id: str,
        succeeded: bool,
        evidence: str,
        now: datetime | None = None,
    ) -> ApprovalSnapshot:
        if not execution_id.strip() or not evidence.strip():
            raise ValueError("execution id and result evidence are required")
        if not self._verify_execution_result(
            approval_id, execution_id.strip(), succeeded, evidence.strip()
        ):
            raise ApprovalConflict("trusted execution result evidence rejected")
        moment = now or datetime.now(UTC)
        with self.engine.begin() as conn:
            row = conn.execute(
                select(approval_records)
                .where(approval_records.c.approval_id == approval_id)
                .with_for_update()
            ).first()
            if row is None:
                raise ApprovalNotFound("approval request not found")
            item = self._snapshot(row)
            if item.execution_state != "RUNNING" or item.execution_id != execution_id:
                raise ApprovalConflict("execution identifier does not match a running execution")
            state: ExecutionState = "SUCCEEDED" if succeeded else "FAILED"
            conn.execute(
                update(approval_records)
                .where(approval_records.c.approval_id == approval_id)
                .values(
                    execution_state=state,
                    execution_evidence=evidence.strip(),
                    updated_at=moment.astimezone(UTC).replace(tzinfo=None),
                )
            )
        return self.get(approval_id)
