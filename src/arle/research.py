"""ARLE T18: a budgeted research question to evidence-package pipeline.

The pipeline is local and deterministic by default:

    fixed local search -> optional explicit --external discovery/citations
    -> active-passage search -> extract -> verify -> compare -> citations

Every successful run returns a versioned evidence package and persists the
run plus its artifacts in the local SQLite database. Git files, notes and
human reading state are never written. The default extract/verify providers
are the existing offline fakes; external discovery is opt-in.
"""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import time
import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable

from .analysis.compare import compare_claims
from .analysis.extract import ExtractionLimits, extract_claims
from .analysis.verify import (
    VerificationLimits,
    claim_id_for,
    verify_claim,
)
from .catalog import search_works
from .citations import render_citations
from .document_store import get_passage
from .errors import ArleError
from .providers.openalex import discover_works
from .providers.openalex_citations import citation_neighbors, normalize_openalex_id
from .retrieval.bm25 import DEFAULT_K, MAX_K, search_passages

SCHEMA_VERSION = "1.0"
PROTOCOL_VERSION = "arle-research-v1"

DEFAULT_MAX_PAPERS = 5
DEFAULT_MAX_CALLS = 8
DEFAULT_MAX_TOKENS = 65536
DEFAULT_MAX_SECONDS = 120.0
DEFAULT_CALL_TIMEOUT_SECONDS = 30.0
MAX_PAPERS = 100
MAX_CALLS = 1000

RUN_NAMESPACE = uuid.uuid5(
    uuid.NAMESPACE_URL, "https://github.com/Aveouter/awesome-agent-research/arle/research-run"
)
ARTIFACT_NAMESPACE = uuid.uuid5(
    uuid.NAMESPACE_URL,
    "https://github.com/Aveouter/awesome-agent-research/arle/research-artifact",
)

SUBSTANTIVE_ASSESSMENTS = frozenset({"supported", "contradicted", "mixed"})

PROVIDER_FAILURE_CODES = frozenset(
    {
        "provider_error",
        "provider_timeout",
        "provider_invalid_response",
        "invalid_provider_json",
        "invalid_extraction",
        "invalid_verifier_response",
        "invalid_provider",
        "invalid_provider_url",
        "provider_not_configured",
    }
)

# Small, fixed English question-word stop list. It is protocol, not NLP: the
# same query always produces the same local search terms.
_STOPWORDS = frozenset(
    """
    a about above after again against all am an and any are as at be because
    been before being below between both but by can could did do does doing
    down during each few for from further had has have having he her here hers
    herself him himself his how i if in into is it its itself just me more most
    my myself no nor not now of off on once only or other our ours ourselves out
    over own same she should so some such than that the their theirs them
    themselves then there these they this those through to too under until up
    very was we were what when where which while who whom why will with would
    you your yours yourself yourselves
    """.split()
)


@dataclass(frozen=True)
class ResearchLimits:
    """Run-wide paper, call, token, time and per-call timeout budgets."""

    max_papers: int = DEFAULT_MAX_PAPERS
    max_calls: int = DEFAULT_MAX_CALLS
    max_tokens: int = DEFAULT_MAX_TOKENS
    max_seconds: float = DEFAULT_MAX_SECONDS
    k: int = DEFAULT_K
    call_timeout_seconds: float = DEFAULT_CALL_TIMEOUT_SECONDS


@dataclass(frozen=True)
class ResearchOutcome:
    """The persisted evidence package and non-fatal diagnostics for the CLI."""

    package: dict[str, object]
    warnings: tuple[dict[str, str], ...] = ()


@dataclass
class _TokenMeter:
    calls: int = 0
    prompt_tokens: int = 0
    response_tokens: int = 0

    @property
    def estimated_tokens(self) -> int:
        return self.prompt_tokens + self.response_tokens


class _MeteredProvider:
    """Count real provider calls and conservative prompt+response tokens."""

    def __init__(self, inner, meter: _TokenMeter) -> None:
        self.inner = inner
        self.meter = meter
        self.name = getattr(inner, "name", type(inner).__name__)

    def generate_json(self, prompt, schema, limits):
        meter = self.meter
        meter.calls += 1
        meter.prompt_tokens += len(prompt.encode("utf-8"))
        raw = self.inner.generate_json(prompt, schema, limits)
        if isinstance(raw, str):
            meter.response_tokens += len(raw.encode("utf-8"))
        return raw


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _canonical_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_positive_float(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
        and float(value) > 0
    )


def validate_question(question: object) -> str:
    if not isinstance(question, str) or not question.strip():
        raise ArleError("invalid_question", "question must be a non-empty string")
    return question.strip()


def validate_limits(limits: ResearchLimits) -> None:
    if not _is_int(limits.max_papers) or not 1 <= limits.max_papers <= MAX_PAPERS:
        raise ArleError(
            "invalid_max_papers",
            "max_papers must be an integer between 1 and %d" % MAX_PAPERS,
        )
    if not _is_int(limits.max_calls) or not 0 <= limits.max_calls <= MAX_CALLS:
        raise ArleError(
            "invalid_max_calls",
            "max_calls must be an integer between 0 and %d" % MAX_CALLS,
        )
    if not _is_int(limits.max_tokens) or limits.max_tokens < 1:
        raise ArleError("invalid_max_tokens", "max_tokens must be a positive integer")
    if not _is_positive_float(limits.max_seconds):
        raise ArleError(
            "invalid_max_seconds", "max_seconds must be a finite number greater than 0"
        )
    if not _is_int(limits.k) or not 1 <= limits.k <= MAX_K:
        raise ArleError("invalid_k", "k must be an integer between 1 and %d" % MAX_K)
    if not _is_positive_float(limits.call_timeout_seconds):
        raise ArleError(
            "invalid_timeout",
            "call_timeout must be a finite number of seconds greater than 0",
        )


def _question_terms(question: str) -> list[str]:
    terms: list[str] = []
    seen: set[str] = set()
    current: list[str] = []
    for character in question:
        if character.isalnum():
            current.append(character.casefold())
            continue
        if current:
            term = "".join(current)
            current = []
            if term not in _STOPWORDS and term not in seen:
                seen.add(term)
                terms.append(term)
    if current:
        term = "".join(current)
        if term not in _STOPWORDS and term not in seen:
            terms.append(term)
    return terms


def _load_work_dict(connection: sqlite3.Connection, work_id: str) -> dict | None:
    row = connection.execute(
        "SELECT work_id, title, year, repo_paper_id FROM works WHERE work_id = ?",
        (work_id,),
    ).fetchone()
    if row is None:
        return None
    aliases = [
        item[0]
        for item in connection.execute(
            "SELECT alias FROM work_aliases WHERE work_id = ? "
            "ORDER BY is_canonical DESC, alias ASC",
            (work_id,),
        )
    ]
    return {
        "work_id": row[0],
        "title": row[1],
        "year": row[2],
        "aliases": aliases,
        "repo_paper_id": row[3],
    }


def _corpus_snapshot(connection: sqlite3.Connection) -> dict[str, object]:
    """Hash the local Work/version/passage corpus before this run changes it."""

    def rows(sql: str) -> list[list[object]]:
        return [list(row) for row in connection.execute(sql).fetchall()]

    works = rows(
        "SELECT work_id, title, year, repo_paper_id FROM works ORDER BY work_id"
    )
    aliases = rows(
        "SELECT alias, work_id, is_canonical FROM work_aliases ORDER BY alias"
    )
    versions = rows(
        "SELECT version_id, work_id, kind, sha256, source_url, version_label "
        "FROM document_versions ORDER BY version_id"
    )
    active = rows(
        "SELECT work_id, version_id FROM active_versions ORDER BY work_id"
    )
    passages = rows(
        "SELECT passage_id, version_id, section, ordinal, text, locator, content_sha256 "
        "FROM passages ORDER BY passage_id"
    )
    payload = {
        "works": works,
        "aliases": aliases,
        "document_versions": versions,
        "active_versions": active,
        "passages": passages,
    }
    snapshot_id = _sha256_text(_canonical_json(payload))
    return {
        "snapshot_id": snapshot_id,
        "algorithm": "sha256",
        "works": len(works),
        "aliases": len(aliases),
        "document_versions": len(versions),
        "active_versions": len(active),
        "passages": len(passages),
    }


def _local_candidates(
    connection: sqlite3.Connection, question: str, max_papers: int, k: int
) -> tuple[dict[str, object], list[dict], list[dict]]:
    """Deterministic term lookup plus an active-passage BM25 probe."""

    terms = _question_terms(question)
    records: dict[str, dict] = {}
    for term in terms:
        works, _total = search_works(connection, term, 1000)
        for work in works:
            record = records.get(work.work_id)
            if record is None:
                record = {"work": work.to_dict(), "matched_terms": []}
                records[work.work_id] = record
            if term not in record["matched_terms"]:
                record["matched_terms"].append(term)

    probe_scores: dict[str, float] = {}
    probe_k = min(MAX_K, max(8, max_papers * max(1, k) * 2))
    probe_query = " ".join(terms) if terms else question
    try:
        probe = search_passages(connection, probe_query, k=probe_k)
    except ArleError as exc:
        if exc.code != "invalid_query":
            raise
        probe = None
    if probe is not None:
        for hit in probe.hits:
            previous = probe_scores.get(hit.work_id)
            if previous is None or hit.score > previous:
                probe_scores[hit.work_id] = hit.score
        for work_id in probe_scores:
            if work_id in records:
                continue
            work = _load_work_dict(connection, work_id)
            if work is not None:
                records[work_id] = {"work": work, "matched_terms": []}

    candidates: list[dict] = []
    for work_id, record in records.items():
        work = record["work"]
        candidates.append(
            {
                "work_id": work_id,
                "title": work["title"],
                "work": work,
                "matched_terms": list(record["matched_terms"]),
                "passage_best_score": probe_scores.get(work_id),
            }
        )

    def _sort_key(candidate: dict):
        score = candidate["passage_best_score"]
        score_key = -float(score) if score is not None else float("inf")
        return (
            -len(candidate["matched_terms"]),
            score_key,
            candidate["title"].casefold(),
            candidate["work_id"],
        )

    candidates.sort(key=_sort_key)
    for rank, candidate in enumerate(candidates, 1):
        candidate["rank"] = rank
    selected = candidates[:max_papers]
    excluded = candidates[max_papers:]
    local_protocol = {
        "strategy": "fixed_lexical_and_active_passage_bm25",
        "query": question,
        "terms": terms,
        "works_scanned": int(
            connection.execute("SELECT COUNT(*) FROM works").fetchone()[0]
        ),
        "candidate_count": len(candidates),
        "truncated": bool(excluded),
        "candidates": [
            {
                "rank": item["rank"],
                "work_id": item["work_id"],
                "title": item["title"],
                "catalog_matches": list(item["matched_terms"]),
                "passage_best_score": item["passage_best_score"],
            }
            for item in candidates
        ],
    }
    return local_protocol, selected, excluded


class _ResearchState:
    def __init__(
        self,
        connection: sqlite3.Connection,
        question: str,
        limits: ResearchLimits,
        extraction_provider,
        verification_provider,
        *,
        extraction_model: str | None,
        verifier_model: str | None,
        clock: Callable[[], float],
        now: Callable[[], str],
        cancellation: Callable[[], bool] | None = None,
    ) -> None:
        self.connection = connection
        self.question = question
        self.limits = limits
        self.clock = clock
        self.now = now
        self.cancellation = cancellation
        self.start_tick = clock()
        self.deadline = self.start_tick + limits.max_seconds
        self.started_at = now()
        self.meter = _TokenMeter()
        self.extraction_provider = _MeteredProvider(extraction_provider, self.meter)
        self.verification_provider = _MeteredProvider(verification_provider, self.meter)
        self.extraction_provider_name = getattr(
            extraction_provider, "name", type(extraction_provider).__name__
        )
        self.verification_provider_name = getattr(
            verification_provider, "name", type(verification_provider).__name__
        )
        self.extraction_model = extraction_model
        self.verifier_model = verifier_model or "fake-verifier"
        self.claims: dict[str, dict] = {}
        self.evidence_snapshots: dict[str, dict] = {}
        self.papers: list[dict] = []
        self.papers_by_work: dict[str, dict] = {}
        self.paper_meta: dict[str, dict] = {}
        self.pending: dict[tuple[str, int, str], dict] = {}
        self.rounds: list[dict] = []
        self.passage_searches: list[dict] = []
        self.budget_events: list[dict] = []
        self.provider_errors: list[dict] = []
        self.stop_requested = False
        self.cancelled = False
        self.extracted_propositions: list[str] = []
        self.extracted_works: set[str] = set()
        self.claims_extracted = 0
        self.gap_researches = 0
        self.external = {
            "enabled": False,
            "performed": False,
            "discover": None,
            "citation_neighbors": [],
            "errors": [],
        }

    # --- budget helpers --------------------------------------------------
    def _remaining_tokens(self) -> int:
        return self.limits.max_tokens - self.meter.estimated_tokens

    def _add_budget(
        self,
        code: str,
        message: str,
        stage: str,
        work_id: str | None = None,
        claim_id: str | None = None,
        *,
        stop: bool = True,
    ) -> None:
        self.budget_events.append(
            {
                "code": code,
                "message": message,
                "stage": stage,
                "work_id": work_id,
                "claim_id": claim_id,
            }
        )
        if stop:
            self.stop_requested = True

    def _add_provider_error(
        self,
        code: str,
        message: str,
        stage: str,
        work_id: str | None = None,
        claim_id: str | None = None,
    ) -> None:
        self.provider_errors.append(
            {
                "code": code,
                "message": message,
                "stage": stage,
                "work_id": work_id,
                "claim_id": claim_id,
            }
        )
        self.stop_requested = True

    def check_cancelled(self) -> bool:
        """Record a cooperative cancel request at the next safe checkpoint."""
        if self.cancelled:
            self.stop_requested = True
            return True
        if self.stop_requested:
            return False
        if self.cancellation is not None and self.cancellation():
            self.cancelled = True
            self.stop_requested = True
            return True
        return False

    def _time_blocker(
        self, stage: str, work_id: str | None = None, claim_id: str | None = None
    ) -> bool:
        if self.stop_requested:
            return True
        if self.check_cancelled():
            return True
        elapsed = self.clock() - self.start_tick
        if elapsed < self.limits.max_seconds:
            return False
        self._add_budget(
            "max_seconds",
            "Time budget exhausted after %.3fs of %ss before stage %s."
            % (elapsed, self.limits.max_seconds, stage),
            stage,
            work_id,
            claim_id,
        )
        return True

    def _budget_blocker(
        self, stage: str, work_id: str | None = None, claim_id: str | None = None
    ) -> bool:
        if self.stop_requested:
            return True
        if self.check_cancelled():
            return True
        if self.meter.calls >= self.limits.max_calls:
            self._add_budget(
                "max_calls",
                "Provider call budget exhausted: %d of %d calls used before stage %s."
                % (self.meter.calls, self.limits.max_calls, stage),
                stage,
                work_id,
                claim_id,
            )
            return True
        if self.meter.estimated_tokens >= self.limits.max_tokens:
            self._add_budget(
                "max_tokens",
                "Token budget exhausted: %d of %d estimated prompt+response "
                "tokens used before stage %s."
                % (self.meter.estimated_tokens, self.limits.max_tokens, stage),
                stage,
                work_id,
                claim_id,
            )
            return True
        return self._time_blocker(stage, work_id, claim_id)

    # --- local search and paper bookkeeping -----------------------------
    def register_selected(self, selected: list[dict]) -> None:
        for candidate in selected:
            work = candidate["work"]
            work_id = work["work_id"]
            version_row = self.connection.execute(
                "SELECT av.version_id, dv.version_label, dv.source_url "
                "FROM active_versions av "
                "JOIN document_versions dv ON dv.version_id = av.version_id "
                "WHERE av.work_id = ?",
                (work_id,),
            ).fetchone()
            version_id = version_row[0] if version_row is not None else None
            version_label = version_row[1] if version_row is not None else None
            source_url = version_row[2] if version_row is not None else None
            paper = {
                "work_id": work_id,
                "title": work["title"],
                "year": work["year"],
                "aliases": list(work["aliases"]),
                "repo_paper_id": work["repo_paper_id"],
                "origin": "local_search",
                "rank": candidate["rank"],
                "status": "candidate",
                "version_id": version_id,
                "version_label": version_label,
                "source_url": source_url,
                "passage_ids": [],
                "claim_ids": [],
                "evidence_ids": [],
                "provenance": {
                    "matched_terms": list(candidate["matched_terms"]),
                    "catalog_match_count": len(candidate["matched_terms"]),
                    "passage_best_score": candidate["passage_best_score"],
                },
            }
            self.papers.append(paper)
            self.papers_by_work[work_id] = paper
            self.paper_meta[work_id] = {
                "searched": False,
                "had_hits": False,
                "extraction_succeeded": False,
                "provider_error": False,
            }

    def add_external_papers(self, candidates: list[object]) -> None:
        start_rank = len(self.papers) + 1
        for offset, candidate in enumerate(candidates):
            if not isinstance(candidate, dict):
                continue
            title = candidate.get("title")
            if not isinstance(title, str) or not title.strip():
                title = "(untitled external candidate)"
            year = candidate.get("year")
            if not isinstance(year, int) or isinstance(year, bool):
                year = None
            self.papers.append(
                {
                    "work_id": None,
                    "title": title,
                    "year": year,
                    "aliases": [],
                    "repo_paper_id": None,
                    "origin": "external_discovery",
                    "rank": start_rank + offset,
                    "status": "external_candidate",
                    "version_id": None,
                    "version_label": None,
                    "source_url": None,
                    "passage_ids": [],
                    "claim_ids": [],
                    "evidence_ids": [],
                    "provenance": dict(candidate),
                }
            )

    # --- independent verification request --------------------------------
    def _verification_request(self, work_id: str, claim: dict) -> dict:
        evidence = []
        for evidence_id in claim["evidence_ids"]:
            passage, _version, digest = get_passage(self.connection, evidence_id)
            evidence.append(
                {
                    "evidence_id": evidence_id,
                    "work_id": work_id,
                    "version_id": passage.version_id,
                    "locator": passage.locator,
                    "content_sha256": digest,
                    "access_status": "accessible",
                }
            )
        return {
            "schema_version": "1.0",
            "work_id": work_id,
            "claim": claim,
            "evidence": evidence,
        }

    def _record_verification(self, detail: dict, round_number: int) -> None:
        claim_block = dict(detail["claim"])
        relations = [
            {
                "evidence_id": item["evidence_id"],
                "relation": item["relation"],
                "reason": item["reason"],
            }
            for item in detail["evidence"]
        ]
        for item in detail["evidence"]:
            snapshot = item.get("snapshot")
            if snapshot is not None:
                self.evidence_snapshots[item["evidence_id"]] = dict(snapshot)
        package_claim = dict(claim_block)
        package_claim["round"] = round_number
        package_claim["relations"] = relations
        package_claim["checks"] = list(detail["checks"])
        self.claims[claim_block["claim_id"]] = package_claim

    # --- one search/extract/verify round ---------------------------------
    def execute_round(
        self,
        round_number: int,
        kind: str,
        trigger: str,
        query: str,
        k: int,
        selected: list[dict],
    ) -> None:
        self.rounds.append(
            {
                "round": round_number,
                "kind": kind,
                "query": query,
                "k": k,
                "work_ids": [candidate["work_id"] for candidate in selected],
                "trigger": trigger,
            }
        )
        for candidate in selected:
            if self.stop_requested:
                break
            work_id = candidate["work_id"]
            paper = self.papers_by_work.get(work_id)
            if paper is None:
                continue
            meta = self.paper_meta[work_id]
            if self._budget_blocker("passage_search", work_id=work_id):
                break

            outcome = search_passages(
                self.connection, query, k=k, work_id=work_id
            )
            meta["searched"] = True
            self.passage_searches.append(
                {
                    "round": round_number,
                    "work_id": work_id,
                    "query": outcome.query,
                    "k": outcome.k,
                    "total": outcome.total,
                    "results": [hit.to_dict() for hit in outcome.hits],
                }
            )
            if outcome.hits:
                meta["had_hits"] = True
                for hit in outcome.hits:
                    if hit.passage_id not in paper["passage_ids"]:
                        paper["passage_ids"].append(hit.passage_id)
            if not outcome.hits:
                continue
            if self._budget_blocker("extract", work_id=work_id):
                break

            try:
                extracted = extract_claims(
                    self.connection,
                    query,
                    work_id,
                    provider=self.extraction_provider,
                    limits=ExtractionLimits(
                        k=k,
                        max_tokens=self._remaining_tokens(),
                        timeout_seconds=self.limits.call_timeout_seconds,
                        max_calls=1,
                    ),
                )
            except ArleError as exc:
                if exc.code == "budget_exhausted":
                    self._add_budget(
                        "max_tokens", exc.message, "extract", work_id=work_id
                    )
                    break
                if exc.code == "no_passages":
                    continue
                if exc.code in PROVIDER_FAILURE_CODES:
                    self._add_provider_error(
                        exc.code, exc.message, "extract", work_id=work_id
                    )
                    meta["provider_error"] = True
                    break
                raise

            self.extracted_works.add(work_id)
            meta["extraction_succeeded"] = True
            extracted_claims = list(extracted.claims)
            self.claims_extracted += len(extracted_claims)
            for extracted_claim in extracted_claims:
                self.extracted_propositions.append(extracted_claim.proposition)

            to_verify: list[tuple[str, dict]] = []
            seen_pairs: set[tuple[str, tuple[str, ...]]] = set()
            for extracted_claim in extracted_claims:
                claim_payload = extracted_claim.to_dict()
                claim_id = claim_id_for(work_id, claim_payload)
                pair = (claim_id, tuple(claim_payload["evidence_ids"]))
                if pair in seen_pairs:
                    continue
                seen_pairs.add(pair)
                existing = self.claims.get(claim_id)
                if existing is not None and set(existing["evidence_ids"]) == set(
                    claim_payload["evidence_ids"]
                ):
                    continue
                to_verify.append((claim_id, claim_payload))

            for _claim_id, claim_payload in to_verify:
                pending_key = (work_id, round_number, claim_payload["claim_id"])
                self.pending[pending_key] = {
                    "work_id": work_id,
                    "round": round_number,
                    "claim_id": claim_payload["claim_id"],
                    "kind": claim_payload["kind"],
                    "proposition": claim_payload["proposition"],
                    "scope": dict(claim_payload["scope"]),
                    "fields": list(claim_payload["fields"]),
                    "evidence_ids": list(claim_payload["evidence_ids"]),
                }
            if not to_verify:
                continue
            if self._time_blocker("extract", work_id):
                break

            for _claim_id, claim_payload in to_verify:
                if self.stop_requested:
                    break
                source_claim_id = claim_payload["claim_id"]
                if self._budget_blocker("verify", work_id, source_claim_id):
                    break
                result = verify_claim(
                    self.connection,
                    self._verification_request(work_id, claim_payload),
                    provider=self.verification_provider,
                    model=self.verifier_model,
                    limits=VerificationLimits(
                        timeout_seconds=self.limits.call_timeout_seconds,
                        max_tokens=self._remaining_tokens(),
                    ),
                )
                for warning in result.warnings:
                    code = warning.get("code") or "provider_error"
                    message = warning.get("message") or ""
                    if code == "budget_exhausted":
                        self._add_budget(
                            "max_tokens",
                            message,
                            "verify",
                            work_id,
                            source_claim_id,
                        )
                    else:
                        self._add_provider_error(
                            code,
                            message,
                            "verify",
                            work_id,
                            source_claim_id,
                        )
                self._record_verification(result.data, round_number)
                self.pending.pop(
                    (work_id, round_number, source_claim_id), None
                )
                if self._time_blocker("verify", work_id, source_claim_id):
                    break

    # --- finalization ----------------------------------------------------
    def has_substantive_claim(self) -> bool:
        return any(
            claim["assessment"] in SUBSTANTIVE_ASSESSMENTS
            for claim in self.claims.values()
        )

    def gap_query(self) -> str:
        parts = [self.question]
        seen = {self.question}
        for proposition in self.extracted_propositions:
            if proposition and proposition not in seen:
                seen.add(proposition)
                parts.append(proposition)
        return " ".join(parts)

    def finalize_papers(self) -> None:
        claim_ids_by_work: dict[str, list[str]] = defaultdict(list)
        for claim in self.claims.values():
            claim_ids_by_work[claim["work_id"]].append(claim["claim_id"])
        pending_works = {item["work_id"] for item in self.pending.values()}
        for paper in self.papers:
            if paper["origin"] != "local_search":
                continue
            work_id = paper["work_id"]
            claim_ids = sorted(claim_ids_by_work.get(work_id, []))
            evidence_ids: set[str] = set()
            for claim_id in claim_ids:
                evidence_ids.update(self.claims[claim_id]["evidence_ids"])
            paper["claim_ids"] = claim_ids
            paper["evidence_ids"] = sorted(evidence_ids)
            meta = self.paper_meta[work_id]
            if claim_ids:
                status = "claims_persisted"
            elif work_id in pending_works:
                status = "claims_pending"
            elif meta["provider_error"]:
                status = "provider_error"
            elif meta["extraction_succeeded"]:
                status = "no_claims"
            elif meta["had_hits"]:
                status = "not_processed"
            elif meta["searched"]:
                status = "no_matching_passages"
            else:
                status = "not_processed"
            paper["status"] = status

    def pending_claims(self) -> list[dict]:
        return list(self.pending.values())

    def evidence_entries(self) -> list[dict]:
        entries: list[dict] = []
        for evidence_id in sorted(self.evidence_snapshots):
            snapshot = self.evidence_snapshots[evidence_id]
            claim_ids = sorted(
                claim["claim_id"]
                for claim in self.claims.values()
                if evidence_id in claim["evidence_ids"]
            )
            entries.append(
                {
                    "evidence_id": evidence_id,
                    "work_id": snapshot["work_id"],
                    "version_id": snapshot["version_id"],
                    "section": snapshot["section"],
                    "ordinal": snapshot["ordinal"],
                    "locator": snapshot["locator"],
                    "content_sha256": snapshot["content_sha256"],
                    "access_status": snapshot["access_status"],
                    "text": snapshot["text"],
                    "checked_at": snapshot["checked_at"],
                    "claim_ids": claim_ids,
                }
            )
        return entries

    def open_questions(
        self,
        comparison: dict | None,
        stop_reason: str,
        local_protocol: dict | None = None,
    ) -> list[dict]:
        items: list[dict] = []

        def add(code, question, detail, work_ids=(), claim_ids=(), evidence_ids=()):
            items.append(
                {
                    "open_question_id": "oq-%d" % (len(items) + 1),
                    "code": code,
                    "question": question,
                    "detail": detail,
                    "work_ids": sorted(set(work_ids)),
                    "claim_ids": sorted(set(claim_ids)),
                    "evidence_ids": sorted(set(evidence_ids)),
                }
            )

        candidate_count = (
            int(local_protocol.get("candidate_count", 0))
            if local_protocol is not None
            else 0
        )
        if candidate_count == 0:
            add(
                "no_local_candidates",
                "Which local papers or passages should be ingested, or which query "
                "terms should be tried for this question?",
                "The fixed local search found no candidate Works for: %s" % self.question,
            )
        elif not any(item["results"] for item in self.passage_searches):
            add(
                "no_matching_passages",
                "Which updated or newly ingested active passages would match this "
                "question?",
                "Candidate Works exist, but no active-version passage matched the "
                "question or its evidence-gap query.",
                work_ids=[paper["work_id"] for paper in self.papers if paper["origin"] == "local_search"],
            )

        if self.budget_events:
            first = self.budget_events[0]
            add(
                "budget_exhausted",
                "Should this question be retried with a larger budget or narrowed "
                "so the run can finish?",
                "The run stopped on %s: %s" % (first["code"], first["message"]),
                work_ids=[first["work_id"]] if first["work_id"] else [],
                claim_ids=[first["claim_id"]] if first["claim_id"] else [],
            )
        if self.provider_errors:
            first = self.provider_errors[0]
            add(
                "provider_error",
                "Should the run be retried after the provider failure, or should "
                "the provider configuration be fixed first?",
                "%s failed at %s: %s" % (first["code"], first["stage"], first["message"]),
                work_ids=[first["work_id"]] if first["work_id"] else [],
                claim_ids=[first["claim_id"]] if first["claim_id"] else [],
            )

        if self.cancelled:
            add(
                "cancelled",
                "Should the cancelled research run be resumed under the same run_id "
                "or submitted again?",
                "The run was cancelled cooperatively before its next stage; only "
                "completed results are included.",
            )

        if not self.claims and stop_reason == "insufficient_evidence" and not items:
            add(
                "insufficient_evidence",
                "What additional local evidence would answer this question?",
                "The pipeline finished without a persisted claim for: %s" % self.question,
            )

        for claim in sorted(self.claims.values(), key=lambda item: item["claim_id"]):
            assessment = claim["assessment"]
            if assessment in ("insufficient", "unverified"):
                code = (
                    "claim_insufficient_evidence"
                    if assessment == "insufficient"
                    else "claim_unverified"
                )
                add(
                    code,
                    "What independent evidence would support or refute claim %s: %s?"
                    % (claim["claim_id"], claim["proposition"]),
                    claim["reason"],
                    work_ids=[claim["work_id"]],
                    claim_ids=[claim["claim_id"]],
                    evidence_ids=claim["evidence_ids"],
                )

        if comparison is not None:
            gaps = comparison.get("gaps") or []
            if gaps:
                counts: dict[str, int] = {}
                ordered_codes: list[str] = []
                all_claim_ids: set[str] = set()
                for gap in gaps:
                    code = str(gap.get("code", "gap"))
                    if code not in counts:
                        counts[code] = 0
                        ordered_codes.append(code)
                    counts[code] += 1
                    if isinstance(gap.get("claim_id"), str):
                        all_claim_ids.add(gap["claim_id"])
                    for claim_id in gap.get("claim_ids") or []:
                        if isinstance(claim_id, str):
                            all_claim_ids.add(claim_id)
                detail = "Comparison gaps: " + ", ".join(
                    "%s (%d)" % (code, counts[code]) for code in ordered_codes
                )
                add(
                    "comparison_gap",
                    "Which missing or mismatched measurement conditions should be "
                    "resolved before comparing these claims?",
                    detail,
                    claim_ids=sorted(all_claim_ids),
                )
            for conflict in comparison.get("conflicts") or []:
                add(
                    "unresolved_conflict",
                    "Which measurement conditions explain the conflicting results "
                    "among these claims?",
                    "Comparable claims report differing values; all original results "
                    "are preserved without averaging.",
                    claim_ids=list(conflict.get("claim_ids") or []),
                    evidence_ids=list(conflict.get("evidence_ids") or []),
                )
        return items

    def set_external(self, external: dict) -> None:
        self.external = external


def _external_search(
    question: str, limits: ResearchLimits, selected: list[dict]
) -> tuple[dict, list[dict]]:
    """Explicit --external discovery and OpenAlex citation lookup.

    Nothing is registered, extracted or inferred from citation edges: these
    are auditable candidates and provenance only.
    """

    protocol = {
        "enabled": True,
        "performed": True,
        "discover": None,
        "citation_neighbors": [],
        "errors": [],
    }
    extra_candidates: list[dict] = []
    try:
        discovered = discover_works(question, limit=limits.max_papers)
        payload = discovered.to_dict()
        protocol["discover"] = payload
        candidates = payload.get("candidates") if isinstance(payload, dict) else None
        if isinstance(candidates, list):
            extra_candidates = [item for item in candidates if isinstance(item, dict)]
    except ArleError as exc:
        protocol["errors"].append({"code": exc.code, "message": exc.message})
    except Exception as exc:  # optional enrichment must not break local evidence
        protocol["errors"].append(
            {"code": "external_error", "message": "%s: %s" % (type(exc).__name__, exc)}
        )

    for candidate in selected:
        aliases = candidate["work"].get("aliases", [])
        openalex_alias = next(
            (
                alias
                for alias in aliases
                if isinstance(alias, str) and alias.startswith("openalex:")
            ),
            None,
        )
        if openalex_alias is None:
            continue
        try:
            openalex_id = normalize_openalex_id(openalex_alias)
            neighbors = citation_neighbors(
                openalex_id,
                direction="both",
                limit=limits.max_papers,
                depth=1,
            )
            protocol["citation_neighbors"].append(neighbors.to_dict())
        except ArleError as exc:
            protocol["errors"].append({"code": exc.code, "message": exc.message})
        except Exception as exc:
            protocol["errors"].append(
                {
                    "code": "external_error",
                    "message": "%s: %s" % (type(exc).__name__, exc),
                }
            )
    return protocol, extra_candidates


def _build_citations(
    connection: sqlite3.Connection, claims: list[dict] | dict
) -> tuple[list[dict], list[dict], dict | None]:
    claim_list = list(claims.values()) if isinstance(claims, dict) else list(claims)
    by_work: dict[str, list[dict]] = defaultdict(list)
    for claim in claim_list:
        by_work[claim["work_id"]].append(claim)
    if not by_work:
        return [], [], None

    references = sorted(by_work)
    bibtex_export = render_citations(connection, references, "bibtex")
    csl_export = render_citations(connection, references, "csl-json")
    csl_by_work = {
        item["work_id"]: item for item in csl_export.data["citations"]
    }
    citations: list[dict] = []
    for bib_item in bibtex_export.data["citations"]:
        work_id = bib_item["work_id"]
        csl_item = csl_by_work.get(work_id)
        if csl_item is None:
            continue
        work_claims = by_work.get(work_id, [])
        claim_ids = sorted(item["claim_id"] for item in work_claims)
        evidence_ids = sorted(
            {eid for item in work_claims for eid in item["evidence_ids"]}
        )
        citations.append(
            {
                "work_id": work_id,
                "citekey": bib_item["citekey"],
                "origin": bib_item["origin"],
                "source_links": bib_item["source_links"],
                "bibtex": bib_item["bibtex"],
                "csl": csl_item["csl"],
                "claim_ids": claim_ids,
                "evidence_ids": evidence_ids,
            }
        )
    warnings: list[dict] = []
    seen_warnings: set[tuple[str, str]] = set()
    for source in (bibtex_export.warnings, csl_export.warnings):
        for warning in source:
            key = (warning.get("code", ""), warning.get("message", ""))
            if key not in seen_warnings:
                seen_warnings.add(key)
                warnings.append(dict(warning))
    exports = {
        "bibtex": bibtex_export.data,
        "csl_json": csl_export.data,
    }
    return citations, warnings, exports


def _build_artifact_descriptors(run_id: str, kinds: list[str]) -> list[dict]:
    descriptors = []
    for ordinal, kind in enumerate(kinds, 1):
        artifact_id = str(
            uuid.uuid5(ARTIFACT_NAMESPACE, "%s\n%d\n%s" % (run_id, ordinal, kind))
        )
        descriptors.append(
            {"artifact_id": artifact_id, "ordinal": ordinal, "kind": kind}
        )
    return descriptors


def _persist_run(
    connection: sqlite3.Connection,
    package: dict,
    artifact_payloads: list[tuple[dict, object]],
    created_at: str,
) -> None:
    records = []
    for descriptor, payload in artifact_payloads:
        content = _canonical_json(payload)
        records.append(
            (descriptor, content, _sha256_text(content))
        )
    try:
        snapshot = package["corpus_snapshot"]
        connection.execute(
            "INSERT INTO research_runs (run_id, schema_version, question, "
            "stop_reason, corpus_snapshot, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                package["run_id"],
                package["schema_version"],
                package["question"],
                package["execution"]["stop_reason"],
                _canonical_json(snapshot),
                created_at,
            ),
        )
        for descriptor, content, content_sha256 in records:
            connection.execute(
                "INSERT INTO research_artifacts (artifact_id, run_id, ordinal, kind, "
                "content, content_sha256, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    descriptor["artifact_id"],
                    package["run_id"],
                    descriptor["ordinal"],
                    descriptor["kind"],
                    content,
                    content_sha256,
                    created_at,
                ),
            )
        connection.commit()
    except Exception:
        connection.rollback()
        raise


def run_research(
    connection: sqlite3.Connection,
    question: str,
    *,
    limits: ResearchLimits | None = None,
    extraction_provider,
    verification_provider,
    extraction_model: str | None = None,
    verifier_model: str | None = None,
    external: bool = False,
    clock: Callable[[], float] = time.monotonic,
    now: Callable[[], str] = _utc_now,
    cancellation: Callable[[], bool] | None = None,
    run_id: str | None = None,
) -> ResearchOutcome:
    """Run the local research pipeline, persist it, and return its package."""

    limits = limits or ResearchLimits()
    question = validate_question(question)
    validate_limits(limits)
    run_id = run_id or str(uuid.uuid4())
    snapshot = _corpus_snapshot(connection)
    local_protocol, selected, excluded = _local_candidates(
        connection, question, limits.max_papers, limits.k
    )

    state = _ResearchState(
        connection,
        question,
        limits,
        extraction_provider,
        verification_provider,
        extraction_model=extraction_model,
        verifier_model=verifier_model,
        clock=clock,
        now=now,
        cancellation=cancellation,
    )
    state.check_cancelled()
    state.register_selected(selected)
    if excluded:
        state._add_budget(
            "max_papers",
            "Local search found %d candidates; max_papers=%d selected the top %d."
            % (len(selected) + len(excluded), limits.max_papers, len(selected)),
            "local_search",
            stop=False,
        )

    if external and not state.check_cancelled():
        external_protocol, extra_candidates = _external_search(
            question, limits, selected
        )
        state.set_external(external_protocol)
        state.add_external_papers(extra_candidates)

    state.execute_round(1, "initial", "initial_local_search", question, limits.k, selected)

    if (
        selected
        and not state.stop_requested
        and not state.has_substantive_claim()
        and state.gap_researches == 0
    ):
        gap_query = state.gap_query()
        gap_k = min(MAX_K, limits.k * 2)
        state.gap_researches = 1
        state.execute_round(
            2,
            "evidence_gap_research",
            "no_substantive_evidence",
            gap_query,
            gap_k,
            selected,
        )

    state.check_cancelled()
    state.finalize_papers()

    comparison = None
    if state.claims:
        comparison = compare_claims(
            connection, sorted(state.claims), question
        )

    citations, citation_warnings, citation_exports = _build_citations(
        connection, state.claims
    )

    if state.cancelled:
        stop_reason = "cancelled"
        stop_detail = (
            "Cancelled cooperatively before the next stage; partial results are retained."
        )
    elif state.provider_errors:
        stop_reason = "provider_error"
        stop_detail = state.provider_errors[0]["message"]
    elif state.budget_events:
        stop_reason = "budget_exhausted"
        stop_detail = state.budget_events[0]["message"]
    elif state.has_substantive_claim():
        stop_reason = "completed"
        stop_detail = None
    else:
        stop_reason = "insufficient_evidence"
        stop_detail = "No substantive verified evidence was found for the question."

    open_questions = state.open_questions(comparison, stop_reason, local_protocol)
    finished_at = now()
    elapsed_ms = int(round((clock() - state.start_tick) * 1000))

    execution = {
        "stop_reason": stop_reason,
        "stop_detail": stop_detail,
        "budgets": {
            "max_papers": limits.max_papers,
            "max_calls": limits.max_calls,
            "max_tokens": limits.max_tokens,
            "max_seconds": limits.max_seconds,
            "k": limits.k,
            "call_timeout_seconds": limits.call_timeout_seconds,
        },
        "usage": {
            "calls": state.meter.calls,
            "prompt_tokens": state.meter.prompt_tokens,
            "response_tokens": state.meter.response_tokens,
            "estimated_tokens": state.meter.estimated_tokens,
            "evidence_gap_researches": state.gap_researches,
            "papers_selected": len(selected),
            "papers_extracted": len(state.extracted_works),
            "claims_extracted": state.claims_extracted,
            "claims_verified": len(state.claims),
        },
        "provider": {
            "extraction": state.extraction_provider_name,
            "verifier": state.verification_provider_name,
            "extraction_model": extraction_model,
            "verifier_model": state.verifier_model,
        },
        "timing": {
            "started_at": state.started_at,
            "finished_at": finished_at,
            "elapsed_ms": elapsed_ms,
        },
        "budget_events": state.budget_events,
        "provider_errors": state.provider_errors,
        "artifacts": [],
        "rounds_used": len(state.rounds),
        "pending_claims": state.pending_claims(),
    }

    package = {
        "schema_version": SCHEMA_VERSION,
        "run_id": run_id,
        "question": question,
        "corpus_snapshot": snapshot,
        "papers": state.papers,
        "claims": [state.claims[cid] for cid in sorted(state.claims)],
        "evidence": state.evidence_entries(),
        "comparisons": comparison,
        "citations": citations,
        "open_questions": open_questions,
        "search_protocol": {
            "protocol_version": PROTOCOL_VERSION,
            "local_search": local_protocol,
            "passage_searches": state.passage_searches,
            "rounds": state.rounds,
            "external": state.external,
            "excluded": [
                {"work_id": item["work_id"], "reason": "max_papers"}
                for item in excluded
            ],
        },
        "execution": execution,
    }

    kinds = ["evidence_package"]
    if comparison is not None:
        kinds.append("comparison")
    if citation_exports is not None:
        kinds.extend(["citations_bibtex", "citations_csl_json"])
    descriptors = _build_artifact_descriptors(run_id, kinds)
    execution["artifacts"] = descriptors

    payload_by_kind: list[tuple[str, object]] = [("evidence_package", package)]
    if comparison is not None:
        payload_by_kind.append(("comparison", comparison))
    if citation_exports is not None:
        payload_by_kind.append(("citations_bibtex", citation_exports["bibtex"]))
        payload_by_kind.append(("citations_csl_json", citation_exports["csl_json"]))
    artifact_payloads = list(zip(descriptors, [payload for _, payload in payload_by_kind]))
    _persist_run(connection, package, artifact_payloads, finished_at)

    return ResearchOutcome(package=package, warnings=tuple(citation_warnings))


def get_research_run(connection: sqlite3.Connection, run_id: str) -> dict:
    """Read one persisted run, its package and its ordered artifacts."""

    if not isinstance(run_id, str) or not run_id.strip():
        raise ArleError("invalid_run_id", "run_id must be a non-empty string")
    wanted = run_id.strip()
    row = connection.execute(
        "SELECT run_id, schema_version, question, stop_reason, corpus_snapshot, created_at "
        "FROM research_runs WHERE run_id = ?",
        (wanted,),
    ).fetchone()
    if row is None:
        raise ArleError(
            "research_run_not_found", "No research run with run_id %r" % wanted
        )
    artifact_rows = connection.execute(
        "SELECT artifact_id, ordinal, kind, content, content_sha256, created_at "
        "FROM research_artifacts WHERE run_id = ? ORDER BY ordinal",
        (wanted,),
    ).fetchall()
    artifacts: list[dict] = []
    package = None
    for artifact in artifact_rows:
        try:
            content = json.loads(artifact[3])
        except (TypeError, ValueError) as exc:
            raise ArleError(
                "research_run_corrupt",
                "Research artifact %r is not valid JSON: %s" % (artifact[0], exc),
            ) from exc
        if artifact[2] == "evidence_package":
            package = content
        artifacts.append(
            {
                "artifact_id": artifact[0],
                "ordinal": artifact[1],
                "kind": artifact[2],
                "content_sha256": artifact[4],
                "created_at": artifact[5],
                "content": content,
            }
        )
    if package is None:
        raise ArleError(
            "research_run_corrupt",
            "Research run %r has no evidence_package artifact" % wanted,
        )
    snapshot = json.loads(row[4])
    return {
        "run": {
            "run_id": row[0],
            "schema_version": row[1],
            "question": row[2],
            "stop_reason": row[3],
            "corpus_snapshot": snapshot,
            "created_at": row[5],
        },
        "package": package,
        "artifacts": artifacts,
    }


__all__ = [
    "SCHEMA_VERSION",
    "PROTOCOL_VERSION",
    "ResearchLimits",
    "ResearchOutcome",
    "run_research",
    "get_research_run",
    "validate_question",
    "validate_limits",
]
