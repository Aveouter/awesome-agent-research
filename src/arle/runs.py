"""ARLE T22: checkpointed, cancellable and idempotent research jobs.

A T18 research run is still a single deterministic pipeline.  This module
puts a durable job record in front of it:

* a fixed, append-only ledger of completed provider-call stages (extract and
  verify) records the prompt hash, raw-output hash and the actual budget used;
* resuming replays those recorded raw outputs, so completed extract/verify
  calls are not made again.  Deterministic read-only steps are recomputed and
  have no side effects;
* one worker at a time holds a CAS-checked lease and every stage write
  verifies the lease token in the same transaction as the insert;
* an idempotency key reuses its run for the same request and raises
  'idempotency_conflict' when the request fingerprint changes;
* cancellation is cooperative: a requested cancel stops before the next
  provider stage and returns the partial evidence package with
  execution.stop_reason = 'cancelled'.

Nothing here writes Git files or human reading state.  All state lives in the
explicit local SQLite database and every budget is measured on actual fake or
real provider calls made by the T18 pipeline.
"""
from __future__ import annotations

import hashlib
import json
import os
import socket
import sqlite3
import time
import uuid
from dataclasses import dataclass
from typing import Callable

from .analysis.verify import build_verifier_provider
from .errors import ArleError
from .providers.generation import DATA_END, DATA_START, build_provider
from .research import (
    _corpus_snapshot,
    _utc_now,
    get_research_run,
    ResearchLimits,
    ResearchOutcome,
    run_research,
    validate_limits,
    validate_question,
)

JOB_SCHEMA_VERSION = "1.0"
DEFAULT_LEASE_SECONDS = 300.0
# The durable provider-call stages, in T18's fixed pipeline order.  A round
# may interleave them per Work (extract then verify for that Work), but a
# verified stage never precedes its extract.
STAGE_ORDER = ("extract", "verify")
TERMINAL_STATES = frozenset({"completed", "cancelled"})
JOB_STATES = frozenset(
    {"queued", "running", "interrupted", "completed", "cancelled"}
)
JOB_STOP_REASONS = frozenset(
    {
        "completed",
        "insufficient_evidence",
        "budget_exhausted",
        "provider_error",
        "cancelled",
        "interrupted",
    }
)
REQUEST_SCHEMA_VERSION = "arle-research-job-request-v1"


@dataclass(frozen=True)
class ResearchJobOutcome:
    """A job view plus its evidence package (None while still interrupted)."""

    package: dict | None
    warnings: tuple[dict[str, str], ...] = ()
    job: dict | None = None


class _CancelReplayMiss(BaseException):
    """A cancel replay needed a provider call that was never checkpointed."""


class _LeaseLostSignal(BaseException):
    """Abort a T18 attempt after its lease token is fenced out.

    This derives from BaseException on purpose: T14/T15 turn ordinary
    exceptions and ArleError from a provider into provider warnings and then
    persist their result.  A stale worker must not reach that persistence.
    """


class _CancelReplayGate:
    """Let a cancelled replay consume recorded outputs, then stop.

    The gate is consulted at every safe checkpoint.  Only after all recorded
    stage outputs have been consumed may it ask the pipeline to stop, so the
    cancelled package contains every completed stage without any new call.
    """

    def __init__(self, total: int) -> None:
        self.total = total
        self.consumed = 0

    def should_cancel(self) -> bool:
        return self.consumed >= self.total


def _canonical_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _one(connection: sqlite3.Connection, sql: str, params=()) -> dict | None:
    cursor = connection.execute(sql, params)
    row = cursor.fetchone()
    if row is None:
        return None
    names = [item[0] for item in cursor.description]
    return {name: row[index] for index, name in enumerate(names)}


def _rows(connection: sqlite3.Connection, sql: str, params=()) -> list[dict]:
    cursor = connection.execute(sql, params)
    names = [item[0] for item in cursor.description]
    return [
        {name: row[index] for index, name in enumerate(names)}
        for row in cursor.fetchall()
    ]


def _require_run_id(run_id: object) -> str:
    if not isinstance(run_id, str) or not run_id.strip():
        raise ArleError("invalid_run_id", "run_id must be a non-empty string")
    return run_id.strip()


def _normalise_idempotency_key(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ArleError(
            "invalid_idempotency_key", "idempotency_key must be a non-empty string"
        )
    return value.strip()


def _default_lease_owner() -> str:
    return "%s:%d:%s" % (socket.gethostname(), os.getpid(), uuid.uuid4().hex[:8])


def _request_dict(
    *,
    question: str,
    limits: ResearchLimits,
    extraction_provider,
    verification_provider,
    extraction_model: str | None,
    verifier_model: str | None,
    external: bool,
) -> dict:
    return {
        "schema_version": REQUEST_SCHEMA_VERSION,
        "question": question,
        "limits": {
            "max_papers": limits.max_papers,
            "max_calls": limits.max_calls,
            "max_tokens": limits.max_tokens,
            "max_seconds": limits.max_seconds,
            "k": limits.k,
            "call_timeout_seconds": limits.call_timeout_seconds,
        },
        "external": bool(external),
        "extraction_provider": getattr(
            extraction_provider, "name", type(extraction_provider).__name__
        ),
        "verification_provider": getattr(
            verification_provider, "name", type(verification_provider).__name__
        ),
        "extraction_model": extraction_model,
        "verifier_model": verifier_model,
    }


def _get_job(connection: sqlite3.Connection, run_id: str) -> dict | None:
    return _one(
        connection,
        "SELECT run_id, question, request_json, request_sha256, corpus_snapshot_id, "
        "idempotency_key, state, stop_reason, stop_detail, attempts, lease_owner, "
        "lease_token, lease_expires_at, cancel_requested, error, warnings_json, "
        "created_at, updated_at, started_at, finished_at "
        "FROM research_jobs WHERE run_id = ?",
        (run_id,),
    )


def _has_research_run(connection: sqlite3.Connection, run_id: str) -> bool:
    return (
        connection.execute(
            "SELECT 1 FROM research_runs WHERE run_id = ?", (run_id,)
        ).fetchone()
        is not None
    )


def _cancel_requested(connection: sqlite3.Connection, run_id: str) -> bool:
    row = connection.execute(
        "SELECT cancel_requested FROM research_jobs WHERE run_id = ?", (run_id,)
    ).fetchone()
    return bool(row is not None and row[0])


def _ensure_lease(connection, run_id: str, lease_token: str) -> None:
    """Raise a non-swallowable fence signal unless this worker owns the run."""

    row = connection.execute(
        "SELECT state, lease_token FROM research_jobs WHERE run_id = ?",
        (run_id,),
    ).fetchone()
    if row is None or row[0] != "running" or row[1] != lease_token:
        raise _LeaseLostSignal(
            "The lease for research run %r is no longer held by this worker."
            % run_id,
        )


def _cancel_or_lease_lost(connection, run_id: str, lease_token: str) -> bool:
    _ensure_lease(connection, run_id, lease_token)
    return _cancel_requested(connection, run_id)


_WRITE_SQL_PREFIXES = ("INSERT", "UPDATE", "DELETE", "REPLACE")


class _FencedConnection:
    """Connection proxy that fences every T18 write on the current lease.

    verify_claim starts its claim/evidence transaction with BEGIN IMMEDIATE.
    The proxy checks the lease token immediately after that lock is acquired;
    no other worker can change the token until the transaction ends.  Plain
    inserts such as _persist_run get the same implicit BEGIN IMMEDIATE +
    check.  A mismatch rolls the transaction back and raises the BaseException
    fence signal so T14/T15's provider-error handling cannot swallow it.
    """

    def __init__(self, connection, run_id: str, lease_token: str) -> None:
        self._connection = connection
        self._run_id = run_id
        self._lease_token = lease_token

    def __getattr__(self, name):
        return getattr(self._connection, name)

    def _check_lease(self) -> None:
        _ensure_lease(self._connection, self._run_id, self._lease_token)

    def _begin_immediate(self) -> None:
        self._connection.execute("BEGIN IMMEDIATE")
        try:
            self._check_lease()
        except BaseException:
            self._connection.rollback()
            raise

    def _before_write(self) -> None:
        if not self._connection.in_transaction:
            self._begin_immediate()
            return
        try:
            self._check_lease()
        except BaseException:
            self._connection.rollback()
            raise

    def execute(self, sql: str, params=()):
        upper = sql.lstrip().upper()
        if upper.startswith("BEGIN IMMEDIATE"):
            cursor = self._connection.execute(sql, params)
            try:
                self._check_lease()
            except BaseException:
                self._connection.rollback()
                raise
            return cursor
        if upper.startswith(_WRITE_SQL_PREFIXES):
            self._before_write()
        return self._connection.execute(sql, params)

    def executemany(self, sql: str, parameters):
        if sql.lstrip().upper().startswith(_WRITE_SQL_PREFIXES):
            self._before_write()
        return self._connection.executemany(sql, parameters)


def _acquire_lease(
    connection: sqlite3.Connection,
    run_id: str,
    owner: str,
    lease_seconds: float,
    lease_clock: Callable[[], float],
    now: Callable[[], str],
) -> str | None:
    """Take the single-writer lease atomically; None means already terminal."""

    token = uuid.uuid4().hex
    try:
        connection.execute("BEGIN IMMEDIATE")
    except sqlite3.Error as exc:
        raise ArleError(
            "run_lease_busy", "Could not start the lease transaction: %s" % exc
        ) from exc
    try:
        job = _one(
            connection,
            "SELECT state, lease_token, lease_owner, lease_expires_at "
            "FROM research_jobs WHERE run_id = ?",
            (run_id,),
        )
        if job is None:
            connection.rollback()
            raise ArleError(
                "research_run_not_found", "No research run with run_id %r" % run_id
            )
        if job["state"] in TERMINAL_STATES:
            connection.rollback()
            return None
        current = lease_clock()
        if (
            job["lease_token"] is not None
            and job["lease_expires_at"] is not None
            and float(job["lease_expires_at"]) > current
        ):
            connection.rollback()
            raise ArleError(
                "run_lease_held",
                "Research run %r is leased by %s until %s; retry after the lease "
                "expires or after the current worker stops."
                % (run_id, job["lease_owner"], job["lease_expires_at"]),
            )
        stamp = now()
        connection.execute(
            "UPDATE research_jobs SET state = 'running', lease_owner = ?, "
            "lease_token = ?, lease_expires_at = ?, attempts = attempts + 1, "
            "started_at = COALESCE(started_at, ?), updated_at = ?, "
            "finished_at = NULL, stop_reason = NULL, stop_detail = NULL, error = NULL "
            "WHERE run_id = ?",
            (owner, token, current + lease_seconds, stamp, stamp, run_id),
        )
        connection.commit()
        return token
    except Exception:
        if connection.in_transaction:
            connection.rollback()
        raise


def _mark_interrupted(
    connection: sqlite3.Connection,
    run_id: str,
    lease_token: str,
    exc: BaseException,
    now_text: str,
) -> None:
    """Record an interrupted attempt without masking the original exception."""

    message = "%s: %s" % (type(exc).__name__, exc)
    try:
        if connection.in_transaction:
            connection.rollback()
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            "UPDATE research_jobs SET state = 'interrupted', "
            "stop_reason = 'interrupted', stop_detail = ?, error = ?, "
            "lease_owner = NULL, lease_token = NULL, lease_expires_at = NULL, "
            "updated_at = ? WHERE run_id = ? AND lease_token = ? AND state = 'running'",
            (message, message, now_text, run_id, lease_token),
        )
        connection.commit()
    except Exception:
        try:
            if connection.in_transaction:
                connection.rollback()
        except Exception:
            pass


def _prompt_detail(stage: str, prompt: str) -> dict:
    """Read the untrusted data block for audit metadata (never for control)."""

    detail: dict[str, object] = {"stage": stage}
    start = prompt.find(DATA_START)
    if start < 0:
        return detail
    cursor = start + len(DATA_START)
    while cursor < len(prompt) and prompt[cursor].isspace():
        cursor += 1
    try:
        data, end = json.JSONDecoder().raw_decode(prompt, cursor)
    except ValueError:
        return detail
    if not prompt[end:].lstrip().startswith(DATA_END) or not isinstance(data, dict):
        return detail
    work_id = data.get("work_id")
    if isinstance(work_id, str):
        detail["work_id"] = work_id
    claim = data.get("claim")
    if isinstance(claim, dict) and isinstance(claim.get("claim_id"), str):
        detail["claim_id"] = claim["claim_id"]
    return detail


def _stage_view(row: dict) -> dict:
    return {
        "ordinal": row["ordinal"],
        "stage": row["stage"],
        "state": row["state"],
        "input_sha256": row["input_sha256"],
        "output_sha256": row["output_sha256"],
        "budget": json.loads(row["budget_json"]),
        "detail": json.loads(row["detail_json"]),
        "attempt": row["attempt"],
        "created_at": row["created_at"],
    }


def _list_stages(connection: sqlite3.Connection, run_id: str) -> list[dict]:
    rows = _rows(
        connection,
        "SELECT ordinal, stage, state, input_sha256, output_sha256, budget_json, "
        "detail_json, attempt, created_at FROM research_job_stages "
        "WHERE run_id = ? ORDER BY ordinal",
        (run_id,),
    )
    return [_stage_view(row) for row in rows]


def _stage_usage(stages: list[dict]) -> dict:
    totals = {
        "calls": 0,
        "prompt_tokens": 0,
        "response_tokens": 0,
        "estimated_tokens": 0,
        "elapsed_ms": 0,
    }
    for stage in stages:
        budget = stage["budget"]
        for key in totals:
            value = budget.get(key)
            if isinstance(value, int) and not isinstance(value, bool):
                totals[key] += value
    totals["stages_completed"] = len(stages)
    return totals


def _legacy_detail(loaded: dict) -> dict:
    """A get-run view for a T18 run that never had a T22 job row."""

    package = loaded["package"]
    run = loaded["run"]
    execution = package["execution"]
    return {
        "schema_version": JOB_SCHEMA_VERSION,
        "run_id": run["run_id"],
        "state": "completed",
        "stop_reason": run["stop_reason"],
        "stop_detail": execution.get("stop_detail"),
        "question": run["question"],
        "created_at": run["created_at"],
        "updated_at": run["created_at"],
        "started_at": execution["timing"]["started_at"],
        "finished_at": execution["timing"]["finished_at"],
        "attempts": 0,
        "idempotency_key": None,
        "request_sha256": None,
        "request": None,
        "cancel_requested": False,
        "error": None,
        "lease": None,
        "stages": [],
        "usage": execution["usage"],
        "budgets": execution["budgets"],
        "warnings": [],
        "package": package,
        "run": run,
        "artifacts": loaded["artifacts"],
    }


def _load_finalized(connection: sqlite3.Connection, run_id: str) -> dict | None:
    try:
        return get_research_run(connection, run_id)
    except ArleError as exc:
        if exc.code == "research_run_not_found":
            return None
        raise


def get_research_job(connection: sqlite3.Connection, run_id: str) -> dict:
    """Return the complete audit view for one research job or legacy run."""

    wanted = _require_run_id(run_id)
    job = _get_job(connection, wanted)
    if job is None:
        loaded = _load_finalized(connection, wanted)
        if loaded is None:
            raise ArleError(
                "research_run_not_found",
                "No research run with run_id %r" % wanted,
            )
        return _legacy_detail(loaded)

    stages = _list_stages(connection, wanted)
    loaded = _load_finalized(connection, wanted)
    package = loaded["package"] if loaded is not None else None
    run = loaded["run"] if loaded is not None else None
    artifacts = loaded["artifacts"] if loaded is not None else []
    request = json.loads(job["request_json"])
    if package is not None:
        usage = package["execution"]["usage"]
        budgets = package["execution"]["budgets"]
    else:
        usage = _stage_usage(stages)
        budgets = dict(request["limits"])
    lease = None
    if job["lease_token"] is not None:
        lease = {
            "owner": job["lease_owner"],
            "expires_at": job["lease_expires_at"],
            "active": float(job["lease_expires_at"] or 0) > time.time(),
        }
    return {
        "schema_version": JOB_SCHEMA_VERSION,
        "run_id": job["run_id"],
        "state": job["state"],
        "stop_reason": job["stop_reason"],
        "stop_detail": job["stop_detail"],
        "question": job["question"],
        "created_at": job["created_at"],
        "updated_at": job["updated_at"],
        "started_at": job["started_at"],
        "finished_at": job["finished_at"],
        "attempts": job["attempts"],
        "idempotency_key": job["idempotency_key"],
        "request_sha256": job["request_sha256"],
        "request": request,
        "cancel_requested": bool(job["cancel_requested"]),
        "error": job["error"],
        "lease": lease,
        "stages": stages,
        "usage": usage,
        "budgets": budgets,
        "warnings": json.loads(job["warnings_json"] or "[]"),
        "package": package,
        "run": run,
        "artifacts": artifacts,
    }


def _stage_budget(prompt: str, raw: str, limits, elapsed_ms: int) -> dict:
    prompt_tokens = len(prompt.encode("utf-8"))
    response_tokens = len(raw.encode("utf-8"))
    return {
        "calls": 1,
        "prompt_tokens": prompt_tokens,
        "response_tokens": response_tokens,
        "estimated_tokens": prompt_tokens + response_tokens,
        "elapsed_ms": elapsed_ms,
        "max_tokens": getattr(limits, "max_tokens", None),
        "max_calls": getattr(limits, "max_calls", None),
        "timeout_seconds": getattr(limits, "timeout_seconds", None),
    }


class _CheckpointedProvider:
    """Replay a recorded stage output, or call the provider and record it."""

    def __init__(
        self,
        *,
        connection: sqlite3.Connection,
        run_id: str,
        lease_token: str,
        stage: str,
        inner,
        lease_seconds: float,
        lease_clock: Callable[[], float],
        now: Callable[[], str],
        attempt: int,
        failpoint=None,
        gate: _CancelReplayGate | None = None,
        name: str | None = None,
    ) -> None:
        self.connection = connection
        self.run_id = run_id
        self.lease_token = lease_token
        self.stage = stage
        self.inner = inner
        self.lease_seconds = lease_seconds
        self.lease_clock = lease_clock
        self.now = now
        self.attempt = attempt
        self.failpoint = failpoint
        self.gate = gate
        if name is None:
            name = getattr(inner, "name", type(inner).__name__)
        self.name = name

    def _record(self, prompt: str, raw: str, limits, elapsed_ms: int) -> dict:
        input_sha256 = _sha256(prompt)
        output_sha256 = _sha256(raw)
        budget = _stage_budget(prompt, raw, limits, elapsed_ms)
        detail = _prompt_detail(self.stage, prompt)
        stamp = self.now()
        connection = self.connection
        try:
            connection.execute("BEGIN IMMEDIATE")
            job = _one(
                connection,
                "SELECT state, lease_token FROM research_jobs WHERE run_id = ?",
                (self.run_id,),
            )
            if (
                job is None
                or job["state"] != "running"
                or job["lease_token"] != self.lease_token
            ):
                connection.rollback()
                raise _LeaseLostSignal(
                    "The lease for research run %r is no longer held by this worker."
                    % self.run_id,
                )
            ordinal = connection.execute(
                "SELECT COALESCE(MAX(ordinal), 0) + 1 FROM research_job_stages "
                "WHERE run_id = ?",
                (self.run_id,),
            ).fetchone()[0]
            connection.execute(
                "INSERT INTO research_job_stages (run_id, ordinal, stage, state, "
                "input_sha256, output_sha256, budget_json, output_json, detail_json, "
                "attempt, created_at) VALUES (?, ?, ?, 'completed', ?, ?, ?, ?, ?, ?, ?)",
                (
                    self.run_id,
                    ordinal,
                    self.stage,
                    input_sha256,
                    output_sha256,
                    _canonical_json(budget),
                    raw,
                    _canonical_json(detail),
                    self.attempt,
                    stamp,
                ),
            )
            connection.execute(
                "UPDATE research_jobs SET updated_at = ?, lease_expires_at = ? "
                "WHERE run_id = ?",
                (stamp, self.lease_clock() + self.lease_seconds, self.run_id),
            )
            connection.commit()
        except Exception:
            if connection.in_transaction:
                connection.rollback()
            raise
        return {
            "run_id": self.run_id,
            "ordinal": ordinal,
            "stage": self.stage,
            "state": "completed",
            "input_sha256": input_sha256,
            "output_sha256": output_sha256,
            "budget": budget,
            "detail": detail,
            "attempt": self.attempt,
            "created_at": stamp,
        }

    def generate_json(self, prompt, schema, limits):
        _ensure_lease(self.connection, self.run_id, self.lease_token)
        input_sha256 = _sha256(prompt)
        cached = _one(
            self.connection,
            "SELECT ordinal, stage, state, input_sha256, output_sha256, output_json "
            "FROM research_job_stages WHERE run_id = ? AND stage = ? "
            "AND input_sha256 = ? AND state = 'completed'",
            (self.run_id, self.stage, input_sha256),
        )
        if cached is not None:
            if _sha256(cached["output_json"]) != cached["output_sha256"]:
                raise ArleError(
                    "run_checkpoint_corrupt",
                    "Recorded output for %s stage %s does not match its hash."
                    % (self.stage, cached["ordinal"]),
                )
            if self.gate is not None:
                self.gate.consumed += 1
            return cached["output_json"]
        if self.gate is not None:
            raise _CancelReplayMiss(
                "Cancelled replay has no recorded %s response for this prompt."
                % self.stage
            )
        if self.inner is None:
            raise ArleError(
                "run_checkpoint_missing",
                "No recorded %s response and no provider is available to resume."
                % self.stage,
            )
        started = time.monotonic()
        raw = self.inner.generate_json(prompt, schema, limits)
        _ensure_lease(self.connection, self.run_id, self.lease_token)
        elapsed_ms = int(round((time.monotonic() - started) * 1000))
        if not isinstance(raw, str):
            # The T14/T15 validators reject non-JSON text as a provider error.
            return raw
        event = self._record(prompt, raw, limits, elapsed_ms)
        if self.failpoint is not None:
            self.failpoint(event)
        return raw


def _resolve_providers(request: dict, extraction_provider, verification_provider):
    if extraction_provider is None:
        extraction_provider = build_provider(
            request["extraction_provider"], model=request["extraction_model"]
        )
    if verification_provider is None:
        verification_provider = build_verifier_provider(
            request["verification_provider"]
        )
    extraction_name = getattr(
        extraction_provider, "name", type(extraction_provider).__name__
    )
    verification_name = getattr(
        verification_provider, "name", type(verification_provider).__name__
    )
    if extraction_name != request["extraction_provider"]:
        raise ArleError(
            "run_request_mismatch",
            "Extraction provider %r does not match the recorded run request %r."
            % (extraction_name, request["extraction_provider"]),
        )
    if verification_name != request["verification_provider"]:
        raise ArleError(
            "run_request_mismatch",
            "Verification provider %r does not match the recorded run request %r."
            % (verification_name, request["verification_provider"]),
        )
    return extraction_provider, verification_provider


def _outcome_for_job(connection: sqlite3.Connection, run_id: str) -> ResearchJobOutcome:
    detail = get_research_job(connection, run_id)
    return ResearchJobOutcome(
        package=detail.get("package"),
        warnings=tuple(detail.get("warnings") or ()),
        job=detail,
    )


def _finish_job(
    connection: sqlite3.Connection,
    run_id: str,
    lease_token: str,
    outcome: ResearchOutcome,
    now_text: str,
) -> ResearchJobOutcome:
    stop_reason = outcome.package["execution"]["stop_reason"]
    state = "cancelled" if stop_reason == "cancelled" else "completed"
    stop_detail = outcome.package["execution"].get("stop_detail")
    warnings_json = _canonical_json(list(outcome.warnings))
    connection.execute("BEGIN IMMEDIATE")
    try:
        job = _one(
            connection,
            "SELECT state, lease_token FROM research_jobs WHERE run_id = ?",
            (run_id,),
        )
        if job is None or job["state"] != "running" or job["lease_token"] != lease_token:
            connection.rollback()
            raise ArleError(
                "run_lease_lost",
                "The lease for research run %r was lost before finalisation." % run_id,
            )
        connection.execute(
            "UPDATE research_jobs SET state = ?, stop_reason = ?, stop_detail = ?, "
            "warnings_json = ?, error = NULL, lease_owner = NULL, lease_token = NULL, "
            "lease_expires_at = NULL, finished_at = ?, updated_at = ? WHERE run_id = ?",
            (state, stop_reason, stop_detail, warnings_json, now_text, now_text, run_id),
        )
        connection.commit()
    except Exception:
        if connection.in_transaction:
            connection.rollback()
        raise
    # Return the in-memory package (a dict preserves its T18 key order) while
    # the job view is rebuilt from the persisted rows for the caller.
    detail = get_research_job(connection, run_id)
    return ResearchJobOutcome(
        package=outcome.package,
        warnings=tuple(outcome.warnings),
        job=detail,
    )


def _reconcile_finished_job(
    connection: sqlite3.Connection,
    run_id: str,
    lease_token: str,
    now_text: str,
) -> ResearchJobOutcome:
    """The T18 row was committed before the job row was: finish that state."""

    loaded = get_research_run(connection, run_id)
    package = loaded["package"]
    stop_reason = package["execution"]["stop_reason"]
    state = "cancelled" if stop_reason == "cancelled" else "completed"
    stop_detail = package["execution"].get("stop_detail")
    connection.execute("BEGIN IMMEDIATE")
    try:
        cursor = connection.execute(
            "UPDATE research_jobs SET state = ?, stop_reason = ?, stop_detail = ?, "
            "error = NULL, lease_owner = NULL, lease_token = NULL, "
            "lease_expires_at = NULL, finished_at = COALESCE(finished_at, ?), "
            "updated_at = ? WHERE run_id = ? AND lease_token = ?",
            (state, stop_reason, stop_detail, now_text, now_text, run_id, lease_token),
        )
        if cursor.rowcount != 1:
            connection.rollback()
            raise ArleError(
                "run_lease_lost",
                "The lease for research run %r was lost while reconciling." % run_id,
            )
        connection.commit()
    except Exception:
        if connection.in_transaction:
            connection.rollback()
        raise
    return _outcome_for_job(connection, run_id)


def _finalize_cancel(
    connection: sqlite3.Connection,
    job: dict,
    lease_token: str,
    *,
    lease_seconds: float,
    lease_clock: Callable[[], float],
    now: Callable[[], str],
    clock: Callable[[], float],
) -> ResearchJobOutcome:
    """Replay recorded stages only, then stop and persist the partial package."""

    request = json.loads(job["request_json"])
    limits = ResearchLimits(**request["limits"])
    total = connection.execute(
        "SELECT COUNT(*) FROM research_job_stages WHERE run_id = ? AND state = 'completed'",
        (job["run_id"],),
    ).fetchone()[0]
    gate = _CancelReplayGate(total)
    shared = dict(
        connection=connection,
        run_id=job["run_id"],
        lease_token=lease_token,
        lease_seconds=lease_seconds,
        lease_clock=lease_clock,
        now=now,
        attempt=job["attempts"],
        gate=gate,
    )
    extraction_step = _CheckpointedProvider(
        stage="extract",
        inner=None,
        name=request["extraction_provider"],
        **shared,
    )
    verification_step = _CheckpointedProvider(
        stage="verify",
        inner=None,
        name=request["verification_provider"],
        **shared,
    )
    outcome = run_research(
        _FencedConnection(connection, job["run_id"], lease_token),
        request["question"],
        limits=limits,
        extraction_provider=extraction_step,
        verification_provider=verification_step,
        extraction_model=request["extraction_model"],
        verifier_model=request["verifier_model"],
        external=False,
        clock=clock,
        now=now,
        cancellation=gate.should_cancel,
        run_id=job["run_id"],
    )
    if outcome.package["execution"]["stop_reason"] != "cancelled":
        raise ArleError(
            "run_cancel_failed",
            "Cancelled replay did not stop at the recorded checkpoint boundary.",
        )
    return _finish_job(connection, job["run_id"], lease_token, outcome, now())


def _run_job(
    connection: sqlite3.Connection,
    run_id: str,
    *,
    extraction_provider=None,
    verification_provider=None,
    lease_owner: str | None = None,
    lease_seconds: float = DEFAULT_LEASE_SECONDS,
    lease_clock: Callable[[], float] = time.time,
    clock: Callable[[], float] = time.monotonic,
    now: Callable[[], str] = _utc_now,
    failpoint=None,
) -> ResearchJobOutcome:
    job = _get_job(connection, run_id)
    if job is None:
        raise ArleError(
            "research_run_not_found", "No research run with run_id %r" % run_id
        )
    if job["state"] in TERMINAL_STATES:
        return _outcome_for_job(connection, run_id)

    owner = lease_owner or _default_lease_owner()
    token = _acquire_lease(connection, run_id, owner, lease_seconds, lease_clock, now)
    if token is None:
        return _outcome_for_job(connection, run_id)

    try:
        job = _get_job(connection, run_id)
        if _has_research_run(connection, run_id):
            return _reconcile_finished_job(connection, run_id, token, now())
        request = json.loads(job["request_json"])
        live_snapshot = _corpus_snapshot(connection)["snapshot_id"]
        if live_snapshot != job["corpus_snapshot_id"]:
            raise ArleError(
                "run_corpus_changed",
                "The local corpus snapshot changed after research run %r was "
                "created. Restore the corpus or start a new run." % run_id,
            )
        if job["cancel_requested"]:
            return _finalize_cancel(
                connection,
                job,
                token,
                lease_seconds=lease_seconds,
                lease_clock=lease_clock,
                now=now,
                clock=clock,
            )
        limits = ResearchLimits(**request["limits"])
        extraction_provider, verification_provider = _resolve_providers(
            request, extraction_provider, verification_provider
        )
        shared = dict(
            connection=connection,
            run_id=run_id,
            lease_token=token,
            lease_seconds=lease_seconds,
            lease_clock=lease_clock,
            now=now,
            attempt=job["attempts"],
            failpoint=failpoint,
        )
        extraction_step = _CheckpointedProvider(
            stage="extract", inner=extraction_provider, **shared
        )
        verification_step = _CheckpointedProvider(
            stage="verify", inner=verification_provider, **shared
        )
        outcome = run_research(
            _FencedConnection(connection, run_id, token),
            request["question"],
            limits=limits,
            extraction_provider=extraction_step,
            verification_provider=verification_step,
            extraction_model=request["extraction_model"],
            verifier_model=request["verifier_model"],
            external=bool(request["external"]),
            clock=clock,
            now=now,
            cancellation=lambda: _cancel_or_lease_lost(connection, run_id, token),
            run_id=run_id,
        )
        return _finish_job(connection, run_id, token, outcome, now())
    except _LeaseLostSignal as exc:
        _mark_interrupted(connection, run_id, token, exc, now())
        raise ArleError("run_lease_lost", str(exc)) from None
    except BaseException as exc:
        _mark_interrupted(connection, run_id, token, exc, now())
        raise


def start_research_job(
    connection: sqlite3.Connection,
    question: str,
    *,
    limits: ResearchLimits | None = None,
    extraction_provider,
    verification_provider,
    extraction_model: str | None = None,
    verifier_model: str | None = None,
    external: bool = False,
    idempotency_key: str | None = None,
    clock: Callable[[], float] = time.monotonic,
    now: Callable[[], str] = _utc_now,
    lease_owner: str | None = None,
    lease_seconds: float = DEFAULT_LEASE_SECONDS,
    lease_clock: Callable[[], float] = time.time,
    failpoint=None,
) -> ResearchJobOutcome:
    """Submit a research job and run it to completion (or interruption).

    Repeating an idempotency key with the same request fingerprint resumes or
    returns that same run.  A different fingerprint is a conflict and no new
    job, stage or provider call is created.
    """

    limits = limits or ResearchLimits()
    question = validate_question(question)
    validate_limits(limits)
    key = _normalise_idempotency_key(idempotency_key)
    request = _request_dict(
        question=question,
        limits=limits,
        extraction_provider=extraction_provider,
        verification_provider=verification_provider,
        extraction_model=extraction_model,
        verifier_model=verifier_model,
        external=external,
    )
    request_json = _canonical_json(request)
    request_sha256 = _sha256(request_json)

    if key is not None:
        existing = _one(
            connection,
            "SELECT run_id, request_sha256 FROM research_jobs WHERE idempotency_key = ?",
            (key,),
        )
        if existing is not None:
            if existing["request_sha256"] != request_sha256:
                raise ArleError(
                    "idempotency_conflict",
                    "Idempotency key %r already belongs to research run %r with a "
                    "different request fingerprint." % (key, existing["run_id"]),
                )
            return _run_job(
                connection,
                existing["run_id"],
                extraction_provider=extraction_provider,
                verification_provider=verification_provider,
                lease_owner=lease_owner,
                lease_seconds=lease_seconds,
                lease_clock=lease_clock,
                clock=clock,
                now=now,
                failpoint=failpoint,
            )

    run_id = str(uuid.uuid4())
    snapshot_id = _corpus_snapshot(connection)["snapshot_id"]
    stamp = now()
    try:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            "INSERT INTO research_jobs (run_id, question, request_json, "
            "request_sha256, corpus_snapshot_id, idempotency_key, state, "
            "cancel_requested, warnings_json, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, 'queued', 0, '[]', ?, ?)",
            (
                run_id,
                question,
                request_json,
                request_sha256,
                snapshot_id,
                key,
                stamp,
                stamp,
            ),
        )
        connection.commit()
    except sqlite3.IntegrityError:
        if connection.in_transaction:
            connection.rollback()
        if key is None:
            raise
        existing = _one(
            connection,
            "SELECT run_id, request_sha256 FROM research_jobs WHERE idempotency_key = ?",
            (key,),
        )
        if existing is None:
            raise
        if existing["request_sha256"] != request_sha256:
            raise ArleError(
                "idempotency_conflict",
                "Idempotency key %r already belongs to research run %r with a "
                "different request fingerprint." % (key, existing["run_id"]),
            )
        return _run_job(
            connection,
            existing["run_id"],
            extraction_provider=extraction_provider,
            verification_provider=verification_provider,
            lease_owner=lease_owner,
            lease_seconds=lease_seconds,
            lease_clock=lease_clock,
            clock=clock,
            now=now,
            failpoint=failpoint,
        )
    except Exception:
        if connection.in_transaction:
            connection.rollback()
        raise

    return _run_job(
        connection,
        run_id,
        extraction_provider=extraction_provider,
        verification_provider=verification_provider,
        lease_owner=lease_owner,
        lease_seconds=lease_seconds,
        lease_clock=lease_clock,
        clock=clock,
        now=now,
        failpoint=failpoint,
    )


def resume_research_job(
    connection: sqlite3.Connection,
    run_id: str,
    *,
    extraction_provider=None,
    verification_provider=None,
    lease_owner: str | None = None,
    lease_seconds: float = DEFAULT_LEASE_SECONDS,
    lease_clock: Callable[[], float] = time.time,
    clock: Callable[[], float] = time.monotonic,
    now: Callable[[], str] = _utc_now,
    failpoint=None,
) -> ResearchJobOutcome:
    """Continue an interrupted job from its recorded stage boundary."""

    wanted = _require_run_id(run_id)
    job = _get_job(connection, wanted)
    if job is None:
        detail = get_research_job(connection, wanted)
        return ResearchJobOutcome(
            package=detail["package"],
            warnings=tuple(detail.get("warnings") or ()),
            job=detail,
        )
    return _run_job(
        connection,
        wanted,
        extraction_provider=extraction_provider,
        verification_provider=verification_provider,
        lease_owner=lease_owner,
        lease_seconds=lease_seconds,
        lease_clock=lease_clock,
        clock=clock,
        now=now,
        failpoint=failpoint,
    )


def cancel_research_job(
    connection: sqlite3.Connection,
    run_id: str,
    *,
    lease_owner: str | None = None,
    lease_seconds: float = DEFAULT_LEASE_SECONDS,
    lease_clock: Callable[[], float] = time.time,
    clock: Callable[[], float] = time.monotonic,
    now: Callable[[], str] = _utc_now,
) -> ResearchJobOutcome:
    """Cooperatively cancel a job and return its auditable partial package.

    A job with an active worker only gets its cancel_requested flag set; the
    worker stops before its next stage and finalises the package.  An idle
    interrupted job replays its recorded stages and is finalised immediately
    with no new provider call.
    """

    wanted = _require_run_id(run_id)
    job = _get_job(connection, wanted)
    if job is None:
        detail = get_research_job(connection, wanted)
        return ResearchJobOutcome(
            package=detail["package"],
            warnings=tuple(detail.get("warnings") or ()),
            job=detail,
        )
    if job["state"] in TERMINAL_STATES:
        return _outcome_for_job(connection, wanted)

    current = lease_clock()
    if (
        job["state"] == "running"
        and job["lease_token"] is not None
        and job["lease_expires_at"] is not None
        and float(job["lease_expires_at"]) > current
    ):
        connection.execute(
            "UPDATE research_jobs SET cancel_requested = 1, updated_at = ? "
            "WHERE run_id = ? AND state = 'running' AND lease_token = ?",
            (now(), wanted, job["lease_token"]),
        )
        connection.commit()
        return _outcome_for_job(connection, wanted)

    owner = lease_owner or _default_lease_owner()
    token = _acquire_lease(connection, wanted, owner, lease_seconds, lease_clock, now)
    if token is None:
        return _outcome_for_job(connection, wanted)
    try:
        connection.execute(
            "UPDATE research_jobs SET cancel_requested = 1, updated_at = ? "
            "WHERE run_id = ?",
            (now(), wanted),
        )
        connection.commit()
        job = _get_job(connection, wanted)
        live_snapshot = _corpus_snapshot(connection)["snapshot_id"]
        if live_snapshot != job["corpus_snapshot_id"]:
            raise ArleError(
                "run_corpus_changed",
                "The local corpus snapshot changed after research run %r was "
                "created. Restore the corpus before cancelling it." % wanted,
            )
        return _finalize_cancel(
            connection,
            job,
            token,
            lease_seconds=lease_seconds,
            lease_clock=lease_clock,
            now=now,
            clock=clock,
        )
    except _LeaseLostSignal as exc:
        _mark_interrupted(connection, wanted, token, exc, now())
        raise ArleError("run_lease_lost", str(exc)) from None
    except BaseException as exc:
        _mark_interrupted(connection, wanted, token, exc, now())
        raise


__all__ = [
    "DEFAULT_LEASE_SECONDS",
    "JOB_SCHEMA_VERSION",
    "JOB_STATES",
    "JOB_STOP_REASONS",
    "STAGE_ORDER",
    "ResearchJobOutcome",
    "start_research_job",
    "resume_research_job",
    "cancel_research_job",
    "get_research_job",
]
