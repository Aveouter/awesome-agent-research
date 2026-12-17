"""Offline benchmark dataset loader and runner for ARLE (T23).

The runner is deliberately standard-library only and never performs network or
model calls.  An adapter supplies a deterministic, local ``profile()`` mapping
and a ``run(case)`` mapping; the runner freezes the dataset hash and metadata
and reports every case plus weighted aggregate metrics.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from ..errors import ArleError
from .metrics import (
    CaseScore,
    aggregate_scores,
    bootstrap_ci,
    make_resamples,
    metric_names,
    paired_bootstrap_ci,
    score_case,
)

SCHEMA_VERSION = "1.0"
REPORT_VERSION = "1.0"
PROTOCOL = "arle.eval.SystemAdapter/1"
DEFAULT_K_VALUES = (1, 5, 10)
DEFAULT_BOOTSTRAP_SAMPLES = 1000
DEFAULT_BOOTSTRAP_CONFIDENCE = 0.95
BUDGET_FIELDS = ("max_tokens", "max_cost_usd", "max_latency_ms")

_META_FIELDS = {
    "type",
    "schema_version",
    "name",
    "corpus_hash",
    "split",
    "seed",
    "budget",
    "k_values",
    "bootstrap",
}
_CASE_FIELDS = {"type", "case_id", "query", "candidates", "gold"}
_GOLD_FIELDS = {"relevant_ids", "answers", "citation_ids"}


@dataclass(frozen=True)
class Dataset:
    """A frozen, validated benchmark fixture loaded from JSONL."""

    name: str
    sha256: str
    corpus_hash: str
    split_name: str
    split_hash: str
    seed: int
    budget: dict[str, float | int | None]
    k_values: tuple[int, ...]
    bootstrap_samples: int
    bootstrap_confidence: float
    bootstrap_seed: int
    cases: tuple[dict[str, Any], ...]


def _invalid(message: str) -> ArleError:
    return ArleError("invalid_dataset", message)


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def _nonempty_str(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _string_list(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _validate_metadata(meta: dict[str, Any], where: str) -> dict[str, Any]:
    unknown = set(meta) - _META_FIELDS
    if unknown:
        raise _invalid(f"{where}: unknown metadata field(s): {sorted(unknown)}")
    if meta.get("type") != "benchmark":
        raise _invalid(f"{where}: the first record must be a benchmark metadata object")
    if meta.get("schema_version") != SCHEMA_VERSION:
        raise _invalid(f"{where}: schema_version must be {SCHEMA_VERSION!r}")
    for field in ("name", "corpus_hash"):
        if not _nonempty_str(meta.get(field)):
            raise _invalid(f"{where}: {field} must be a non-empty string")
    split = meta.get("split")
    if not isinstance(split, dict) or set(split) != {"name", "hash"}:
        raise _invalid(f"{where}: split must be an object with name and hash")
    if not _nonempty_str(split.get("name")) or not _nonempty_str(split.get("hash")):
        raise _invalid(f"{where}: split.name and split.hash must be non-empty strings")
    seed = meta.get("seed")
    if not _is_int(seed) or seed < 0:
        raise _invalid(f"{where}: seed must be a non-negative integer")

    budget_source = meta.get("budget", {})
    if not isinstance(budget_source, dict):
        raise _invalid(f"{where}: budget must be an object")
    unknown_budget = set(budget_source) - set(BUDGET_FIELDS)
    if unknown_budget:
        raise _invalid(f"{where}: unknown budget field(s): {sorted(unknown_budget)}")
    budget: dict[str, float | int | None] = {}
    for field in BUDGET_FIELDS:
        value = budget_source.get(field)
        if value is not None and (not _is_number(value) or value < 0):
            raise _invalid(f"{where}: budget.{field} must be null or a non-negative number")
        budget[field] = value

    k_values = meta.get("k_values", list(DEFAULT_K_VALUES))
    if (
        not isinstance(k_values, list)
        or not k_values
        or not all(_is_int(k) and k > 0 for k in k_values)
        or any(left >= right for left, right in zip(k_values, k_values[1:]))
    ):
        raise _invalid(f"{where}: k_values must be a strictly increasing list of positive integers")

    bootstrap_source = meta.get("bootstrap", {})
    if not isinstance(bootstrap_source, dict):
        raise _invalid(f"{where}: bootstrap must be an object")
    unknown_bootstrap = set(bootstrap_source) - {"samples", "confidence", "seed"}
    if unknown_bootstrap:
        raise _invalid(f"{where}: unknown bootstrap field(s): {sorted(unknown_bootstrap)}")
    samples = bootstrap_source.get("samples", DEFAULT_BOOTSTRAP_SAMPLES)
    confidence = bootstrap_source.get("confidence", DEFAULT_BOOTSTRAP_CONFIDENCE)
    bootstrap_seed = bootstrap_source.get("seed", seed)
    if not _is_int(samples) or samples <= 0:
        raise _invalid(f"{where}: bootstrap.samples must be a positive integer")
    if not _is_number(confidence) or not 0 < confidence < 1:
        raise _invalid(f"{where}: bootstrap.confidence must be between 0 and 1")
    if not _is_int(bootstrap_seed) or bootstrap_seed < 0:
        raise _invalid(f"{where}: bootstrap.seed must be a non-negative integer")

    return {
        "name": meta["name"],
        "corpus_hash": meta["corpus_hash"],
        "split_name": split["name"],
        "split_hash": split["hash"],
        "seed": seed,
        "budget": budget,
        "k_values": tuple(k_values),
        "bootstrap_samples": samples,
        "bootstrap_confidence": float(confidence),
        "bootstrap_seed": bootstrap_seed,
    }


def _validate_case(record: dict[str, Any], where: str) -> dict[str, Any]:
    if record.get("type") != "case":
        raise _invalid(f"{where}: expected a case record with type \"case\"")
    unknown = set(record) - _CASE_FIELDS
    if unknown:
        raise _invalid(f"{where}: unknown case field(s): {sorted(unknown)}")
    case_id = record.get("case_id")
    if not _nonempty_str(case_id):
        raise _invalid(f"{where}: case_id must be a non-empty string")
    query = record.get("query")
    if not _nonempty_str(query):
        raise _invalid(f"{where}: case {case_id!r} query must be a non-empty string")

    candidates = record.get("candidates", [])
    if not isinstance(candidates, list):
        raise _invalid(f"{where}: case {case_id!r} candidates must be a list")
    seen_candidate_ids: set[str] = set()
    normalized_candidates: list[dict[str, Any]] = []
    for position, candidate in enumerate(candidates):
        if not isinstance(candidate, dict):
            raise _invalid(f"{where}: candidate {position} must be an object")
        candidate_id = candidate.get("id")
        if not _nonempty_str(candidate_id):
            raise _invalid(f"{where}: candidate {position} id must be a non-empty string")
        if candidate_id in seen_candidate_ids:
            raise _invalid(f"{where}: duplicate candidate id {candidate_id!r} in case {case_id!r}")
        seen_candidate_ids.add(candidate_id)
        if "text" in candidate and not isinstance(candidate["text"], str):
            raise _invalid(f"{where}: candidate {candidate_id!r} text must be a string")
        normalized_candidates.append(dict(candidate))

    gold = record.get("gold", {})
    if not isinstance(gold, dict):
        raise _invalid(f"{where}: case {case_id!r} gold must be an object")
    unknown_gold = set(gold) - _GOLD_FIELDS
    if unknown_gold:
        raise _invalid(f"{where}: unknown gold field(s): {sorted(unknown_gold)}")
    normalized_gold: dict[str, list[str]] = {}
    for field in ("relevant_ids", "answers", "citation_ids"):
        value = gold.get(field, [])
        if not _string_list(value):
            raise _invalid(f"{where}: gold.{field} must be a list of strings")
        normalized_gold[field] = list(value)

    return {
        "case_id": case_id,
        "query": query,
        "candidates": normalized_candidates,
        "gold": normalized_gold,
    }


def load_dataset(path: str | Path) -> Dataset:
    """Load and validate a local JSONL benchmark fixture (UTF-8, optional BOM)."""
    file_path = Path(path)
    try:
        raw = file_path.read_bytes()
    except OSError as exc:
        raise ArleError("dataset_unreadable", f"Cannot read dataset {file_path}: {exc}") from exc
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise _invalid(f"Dataset {file_path} is not valid UTF-8: {exc}") from exc

    records: list[tuple[int, dict[str, Any]]] = []
    for line_number, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped:
            continue
        try:
            record = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise _invalid(f"line {line_number}: invalid JSON: {exc.msg}") from exc
        if not isinstance(record, dict):
            raise _invalid(f"line {line_number}: each JSONL record must be an object")
        records.append((line_number, record))
    if not records:
        raise _invalid("dataset is empty; the first record must be benchmark metadata")

    first_line, meta = records[0]
    metadata = _validate_metadata(meta, f"line {first_line}")

    cases: list[dict[str, Any]] = []
    seen_case_ids: set[str] = set()
    for line_number, record in records[1:]:
        where = f"line {line_number}"
        case = _validate_case(record, where)
        case_id = case["case_id"]
        if case_id in seen_case_ids:
            raise _invalid(f"{where}: duplicate case_id {case_id!r}")
        seen_case_ids.add(case_id)
        cases.append(case)
    if not cases:
        raise _invalid("dataset must contain at least one case")

    return Dataset(
        name=metadata["name"],
        sha256=hashlib.sha256(raw).hexdigest(),
        corpus_hash=metadata["corpus_hash"],
        split_name=metadata["split_name"],
        split_hash=metadata["split_hash"],
        seed=metadata["seed"],
        budget=metadata["budget"],
        k_values=metadata["k_values"],
        bootstrap_samples=metadata["bootstrap_samples"],
        bootstrap_confidence=metadata["bootstrap_confidence"],
        bootstrap_seed=metadata["bootstrap_seed"],
        cases=tuple(cases),
    )


USAGE_FIELDS = ("latency_ms", "tokens", "cost_usd")
NA_REASON = "zero_denominator"
_TOKEN_RE = re.compile(r"\w+", re.UNICODE)


@runtime_checkable
class SystemAdapter(Protocol):
    """The narrow seam a benchmark system implements: profile() and run(case)."""

    def profile(self) -> Mapping[str, object]:
        ...

    def run(self, case: Mapping[str, object]) -> Mapping[str, object]:
        ...


class LocalLexicalAdapter:
    r"""Deterministic local baseline: rank candidates by query-token overlap.

    Query and candidate text are casefolded and tokenised with ``\w+``.  The
    score is the number of distinct query tokens also present in the candidate,
    sorted descending; equal scores keep the fixture candidate order.  No model,
    network or random call is made.
    """

    def profile(self) -> Mapping[str, object]:
        return {
            "name": "local",
            "version": "1",
            "kind": "lexical-overlap",
            "model_version": "local-lexical-v1",
            "network": False,
        }

    def run(self, case: Mapping[str, object]) -> Mapping[str, object]:
        query_text = case.get("query", "")
        query_tokens = set(_TOKEN_RE.findall(str(query_text).casefold()))
        scored: list[tuple[int, int, str]] = []
        for position, candidate in enumerate(case.get("candidates", [])):
            text = candidate.get("text", "") if isinstance(candidate, Mapping) else ""
            tokens = set(_TOKEN_RE.findall(str(text).casefold()))
            scored.append((-len(query_tokens & tokens), position, candidate["id"]))
        scored.sort()
        return {"ranked_ids": [candidate_id for _, _, candidate_id in scored]}


class CandidateOrderAdapter:
    """Baseline that returns fixture candidates in their given order."""

    def profile(self) -> Mapping[str, object]:
        return {
            "name": "candidate-order",
            "version": "1",
            "kind": "candidate-order",
            "model_version": "candidate-order-v1",
            "network": False,
        }

    def run(self, case: Mapping[str, object]) -> Mapping[str, object]:
        return {"ranked_ids": [candidate["id"] for candidate in case.get("candidates", [])]}


_BUILTIN_SYSTEMS = {
    "local": LocalLexicalAdapter,
    "candidate-order": CandidateOrderAdapter,
}


def get_system(name: str) -> SystemAdapter:
    """Return a built-in benchmark adapter by CLI name."""
    factory = _BUILTIN_SYSTEMS.get(name)
    if factory is None:
        available = ", ".join(sorted(_BUILTIN_SYSTEMS))
        raise ArleError(
            "unknown_system",
            f"Unknown ARLE eval system {name!r}. Available: {available}.",
        )
    return factory()


def _normalize_output(
    raw: object,
) -> tuple[dict[str, Any], dict[str, float | int | None]]:
    """Validate a system output mapping and return its canonical fields + telemetry."""
    if not isinstance(raw, Mapping):
        raise ValueError("output must be a JSON object")
    ranked = raw.get("ranked_ids", [])
    if not isinstance(ranked, list) or any(
        not isinstance(item, str) or not item for item in ranked
    ):
        raise ValueError("ranked_ids must be a list of non-empty strings")
    if len(set(ranked)) != len(ranked):
        raise ValueError("ranked_ids must not contain duplicates")
    answer = raw.get("answer")
    if answer is not None and not isinstance(answer, str):
        raise ValueError("answer must be a string or null")
    citations = raw.get("citations", [])
    if not isinstance(citations, list) or any(
        not isinstance(item, str) or not item for item in citations
    ):
        raise ValueError("citations must be a list of non-empty strings")
    telemetry: dict[str, float | int | None] = {}
    for field in USAGE_FIELDS:
        value = raw.get(field)
        if value is not None and (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or value < 0
        ):
            raise ValueError(f"{field} must be null or a non-negative finite number")
        telemetry[field] = value
    output = {"ranked_ids": list(ranked), "answer": answer, "citations": list(citations)}
    return output, telemetry


def _na_map(values: Mapping[str, float | None]) -> dict[str, str]:
    return {name: NA_REASON for name, value in values.items() if value is None}


def _usage_summary(case_records: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    summary: dict[str, dict[str, Any]] = {}
    for field in USAGE_FIELDS:
        present = [record[field] for record in case_records if record[field] is not None]
        observed = len(present)
        missing = len(case_records) - observed
        if missing == 0 and observed > 0:
            total = math.fsum(present)
            mean = total / observed
        else:
            total = None
            mean = None
        summary[field] = {
            "total": total,
            "mean": mean,
            "observed": observed,
            "missing": missing,
        }
    return summary


def _profile_for(name: str, adapter: object) -> dict[str, Any]:
    profile_method = getattr(adapter, "profile", None)
    run_method = getattr(adapter, "run", None)
    if not callable(profile_method) or not callable(run_method):
        raise ArleError(
            "invalid_system_profile",
            f"System {name!r} must provide callable profile() and run(case) methods.",
        )
    try:
        raw_profile = profile_method()
    except Exception as exc:  # noqa: BLE001 - adapter faults are reported, not swallowed
        raise ArleError(
            "invalid_system_profile",
            f"System {name!r} profile() raised {type(exc).__name__}: {exc}",
        ) from exc
    if not isinstance(raw_profile, Mapping):
        raise ArleError(
            "invalid_system_profile", f"System {name!r} profile() must return an object."
        )
    profile = dict(raw_profile)
    try:
        json.dumps(profile, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ArleError(
            "invalid_system_profile",
            f"System {name!r} profile() must be JSON serializable: {exc}",
        ) from exc
    model_version = profile.get("model_version")
    if not isinstance(model_version, str) or not model_version.strip():
        raise ArleError(
            "invalid_system_profile",
            f"System {name!r} profile() must include a non-empty model_version string.",
        )
    return profile


def run_benchmark(
    dataset: Dataset,
    systems: Sequence[tuple[str, SystemAdapter]],
) -> dict[str, Any]:
    """Run the systems over every case and return the complete report object."""
    if not systems:
        raise ValueError("at least one (name, adapter) system is required")
    names = [name for name, _ in systems]
    if len(set(names)) != len(names):
        raise ValueError("system names must be unique within one run")
    k_values = dataset.k_values
    metric_keys = metric_names(k_values)
    resamples = make_resamples(
        len(dataset.cases), dataset.bootstrap_samples, dataset.bootstrap_seed
    )

    system_entries: list[dict[str, Any]] = []
    system_scores: list[list[CaseScore]] = []
    for name, adapter in systems:
        profile = _profile_for(name, adapter)
        case_records: list[dict[str, Any]] = []
        scores: list[CaseScore] = []
        for case in dataset.cases:
            status = "ok"
            error: str | None = None
            output: dict[str, Any] | None = None
            telemetry: dict[str, float | int | None] = dict.fromkeys(USAGE_FIELDS)
            try:
                raw_output = adapter.run(copy.deepcopy(case))
            except Exception as exc:  # noqa: BLE001 - one failed case must not abort the run
                status = "failed"
                error = f"{type(exc).__name__}: {exc}"
            else:
                try:
                    output, telemetry = _normalize_output(raw_output)
                except ValueError as exc:
                    status = "failed"
                    error = f"invalid_output: {exc}"
                    output = None
                    telemetry = dict.fromkeys(USAGE_FIELDS)
            if status == "ok":
                score = score_case(output, case["gold"], k_values)
            else:
                score = score_case({}, case["gold"], k_values)
            scores.append(score)
            record: dict[str, Any] = {
                "case_id": case["case_id"],
                "query": case["query"],
                "status": status,
                "error": error,
                "output": output,
                "metrics": score.values,
                "na": _na_map(score.values),
            }
            record.update(telemetry)
            case_records.append(record)

        aggregate_values = aggregate_scores(scores)
        aggregate_ci: dict[str, dict[str, float] | None] = {}
        for key in metric_keys:
            aggregate_ci[key] = bootstrap_ci(
                [score.values[key] for score in scores],
                [score.weights[key] for score in scores],
                resamples,
                dataset.bootstrap_confidence,
            )
        denominators: dict[str, float | int] = {}
        for key in metric_keys:
            total = math.fsum(score.weights[key] for score in scores)
            denominators[key] = int(total) if total.is_integer() else total
        aggregate = {
            "total_cases": len(case_records),
            "ok_cases": sum(1 for record in case_records if record["status"] == "ok"),
            "failed_cases": sum(1 for record in case_records if record["status"] == "failed"),
            "metrics": aggregate_values,
            "na": _na_map(aggregate_values),
            "denominators": denominators,
            "ci": aggregate_ci,
            "usage": _usage_summary(case_records),
        }
        system_entries.append(
            {
                "name": name,
                "profile": profile,
                "model_version": profile["model_version"],
                "cases": case_records,
                "aggregate": aggregate,
            }
        )
        system_scores.append(scores)

    comparisons: list[dict[str, Any]] = []
    baseline_scores = system_scores[0]
    for index in range(1, len(systems)):
        candidate_scores = system_scores[index]
        delta: dict[str, float | None] = {}
        comparison_ci: dict[str, dict[str, float] | None] = {}
        for key in metric_keys:
            value, interval = paired_bootstrap_ci(
                [score.values[key] for score in candidate_scores],
                [score.weights[key] for score in candidate_scores],
                [score.values[key] for score in baseline_scores],
                [score.weights[key] for score in baseline_scores],
                resamples,
                dataset.bootstrap_confidence,
            )
            delta[key] = value
            comparison_ci[key] = interval
        comparisons.append(
            {
                "baseline": names[0],
                "system": names[index],
                "delta": delta,
                "ci": comparison_ci,
                "na": _na_map(delta),
            }
        )

    report = {
        "report_version": REPORT_VERSION,
        "meta": {
            "dataset": {
                "name": dataset.name,
                "sha256": dataset.sha256,
                "cases": len(dataset.cases),
            },
            "corpus_hash": dataset.corpus_hash,
            "split": {"name": dataset.split_name, "hash": dataset.split_hash},
            "seed": dataset.seed,
            "budget": dict(dataset.budget),
            "k_values": list(k_values),
            "bootstrap": {
                "samples": dataset.bootstrap_samples,
                "confidence": dataset.bootstrap_confidence,
                "seed": dataset.bootstrap_seed,
            },
            "protocol": PROTOCOL,
        },
        "systems": system_entries,
        "comparisons": comparisons,
    }
    return report


def render_report(report: Mapping[str, Any]) -> str:
    """Deterministic JSON text for a report (UTF-8 friendly, no NaN, trailing newline)."""
    return json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n"


def _git_ancestor(path: Path) -> Path | None:
    parent = path.parent
    for candidate in (parent, *parent.parents):
        if (candidate / ".git").exists():
            return candidate
    return None


def resolve_report_path(raw: str | Path) -> Path:
    """Resolve an ``--out`` path and refuse any path inside a Git work tree."""
    path = Path(raw).expanduser()
    try:
        path = path.resolve()
    except OSError as exc:
        raise ArleError("report_unwritable", f"Cannot resolve report path: {exc}") from exc
    repo = _git_ancestor(path)
    if repo is not None:
        raise ArleError(
            "report_in_git_repo",
            f"Refusing to write a report inside a Git work tree ({repo}); keep reports outside the repository.",
        )
    if path.exists() and path.is_dir():
        raise ArleError("report_unwritable", f"Report path is a directory: {path}")
    return path


def write_report(path: str | Path, report: Mapping[str, Any]) -> Path:
    """Write deterministic UTF-8 report bytes, creating the parent directory."""
    target = Path(path)
    payload = render_report(report).encode("utf-8")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
    except OSError as exc:
        raise ArleError("report_unwritable", f"Cannot write report {target}: {exc}") from exc
    return target