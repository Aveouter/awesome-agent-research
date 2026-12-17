"""Cross-paper comparison gate and conditional synthesis inputs (ARLE T16).

The comparison is deliberately mechanical and auditable.  It reads only the
claims and evidence relations already persisted by T15, aligns them on nine
explicit experimental conditions, and never averages, ranks or resolves
conflicting results.  Percent and proportion are the only units with a
deterministic conversion (to a 0..1 proportion scale); every other unit only
compares when it is textually identical.  Nothing is written to the database.
"""
from __future__ import annotations

import math
import re
import sqlite3
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from decimal import Decimal, InvalidOperation

from ..errors import ArleError
from .verify import get_claim

CONTRACT_VERSION = "arle-compare-v1"

DIMENSIONS = (
    "dataset",
    "split",
    "metric",
    "unit",
    "budget",
    "model",
    "version",
    "baseline",
    "task",
)
SCOPE_DIMENSIONS = ("dataset", "split", "metric", "unit", "budget", "model")
FIELD_DIMENSIONS = {
    "version": ("version", "model_version"),
    "baseline": ("baseline",),
    "task": ("task",),
}
INFERENCE_KINDS = ("inference", "hypothesis")

_PERCENT_UNITS = {"%", "percent", "percentage", "pct"}
_PROPORTION_UNITS = {"proportion"}


def _collapse(text: object) -> str:
    return " ".join(str(text).split())


def _field_token(name: object) -> str:
    return re.sub(r"[\W_]+", "_", str(name).strip().casefold()).strip("_")


def _is_finite_number(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _is_simple_scalar(value: object) -> bool:
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, bool):
        return True
    return _is_finite_number(value)


def _canonical_scalar(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return _collapse(value).casefold()
    return str(value)


def _json_number(value: Decimal):
    """Render a Decimal as a JSON number without float noise."""
    if value == value.to_integral_value():
        return int(value)
    return float(value)


def _to_decimal(value: object) -> Decimal | None:
    if not _is_finite_number(value):
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


def _unit_info(unit: object) -> dict[str, object] | None:
    """Return the conservative unit normalisation, or None when unit is absent."""
    if not isinstance(unit, str) or not unit.strip():
        return None
    raw = _collapse(unit)
    folded = raw.casefold()
    if folded in _PERCENT_UNITS:
        return {
            "raw": raw,
            "family": "percent",
            "normalized_unit": "proportion",
            "factor": Decimal("0.01"),
        }
    if folded in _PROPORTION_UNITS:
        return {
            "raw": raw,
            "family": "proportion",
            "normalized_unit": "proportion",
            "factor": Decimal("1"),
        }
    return {
        "raw": raw,
        "family": "other",
        "normalized_unit": folded,
        "factor": Decimal("1"),
    }


def _scope_dimension(
    claim: Mapping[str, object], dimension: str, evidence_ids: Sequence[str]
) -> dict[str, object] | None:
    scope = claim.get("scope") or {}
    value = scope.get(dimension) if isinstance(scope, Mapping) else None
    if isinstance(value, str):
        cleaned = _collapse(value)
        if not cleaned:
            return None
        return {
            "value": cleaned,
            "key": cleaned.casefold(),
            "evidence_ids": list(evidence_ids),
            "source": "scope",
        }
    if _is_simple_scalar(value):
        return {
            "value": value,
            "key": _canonical_scalar(value),
            "evidence_ids": list(evidence_ids),
            "source": "scope",
        }
    return None


def _field_dimension(claim: Mapping[str, object], dimension: str) -> dict[str, object] | None:
    """Read version/baseline/task metadata from reported claim fields.

    T14/T15 scope has exactly six keys.  The three additional T16 alignment
    dimensions therefore live as reported fields with one of the documented
    names.  Missing or conflicting field values mean "missing", never a guess.
    """
    fields = claim.get("fields") or []
    aliases = set(FIELD_DIMENSIONS[dimension])
    matches = [
        item
        for item in fields
        if isinstance(item, Mapping) and _field_token(item.get("name", "")) in aliases
    ]
    if not matches:
        return None
    reported = [
        item
        for item in matches
        if item.get("status") == "reported" and _is_simple_scalar(item.get("value"))
    ]
    if not reported:
        return None
    keys = {_canonical_scalar(item["value"]) for item in reported}
    if len(keys) != 1:
        return None
    evidence: list[str] = []
    for item in reported:
        for evidence_id in item.get("evidence_ids") or []:
            if evidence_id not in evidence:
                evidence.append(evidence_id)
    first = reported[0]["value"]
    display = _collapse(first) if isinstance(first, str) else first
    return {
        "value": display,
        "key": next(iter(keys)),
        "evidence_ids": evidence,
        "source": "field",
    }


def _select_result(claim: Mapping[str, object]):
    """Pick the reported numeric result field without guessing across metrics."""
    fields = claim.get("fields") or []
    scope = claim.get("scope") or {}
    metric = scope.get("metric") if isinstance(scope, Mapping) else None
    metric_token = _field_token(metric) if isinstance(metric, str) and metric.strip() else ""
    if metric_token:
        exact = [
            item
            for item in fields
            if isinstance(item, Mapping)
            and _field_token(item.get("name", "")) == metric_token
        ]
    else:
        exact = []
    if len(exact) == 1:
        field = exact[0]
        status = field.get("status")
        if status != "reported":
            return None, "ambiguous_result" if status == "ambiguous" else "missing_result"
        if not _is_finite_number(field.get("value")):
            return None, "missing_result"
        return field, "reported"
    if len(exact) > 1:
        return None, "ambiguous_result"
    numeric = [
        item
        for item in fields
        if isinstance(item, Mapping)
        and item.get("status") == "reported"
        and _is_finite_number(item.get("value"))
    ]
    if len(numeric) == 1:
        return numeric[0], "reported"
    if len(numeric) > 1:
        return None, "ambiguous_result"
    return None, "missing_result"


def _evidence_relation_rows(detail: Mapping[str, object]) -> list[dict[str, object]]:
    relations: list[dict[str, object]] = []
    for item in detail.get("evidence") or []:
        relations.append(
            {
                "evidence_id": item.get("evidence_id"),
                "relation": item.get("relation"),
                "reason": item.get("reason"),
            }
        )
    return relations


def _build_record(
    detail: Mapping[str, object], work: Mapping[str, object] | None
) -> tuple[dict[str, object], dict[str, object]]:
    claim = detail["claim"]
    evidence = detail.get("evidence") or []
    evidence_ids = list(claim.get("evidence_ids") or [])
    recorded_assessment = str(claim.get("assessment") or "unverified")
    effective_assessment = recorded_assessment if evidence_ids else "unverified"
    relations = _evidence_relation_rows(detail)
    verified = bool(
        evidence_ids
        and recorded_assessment == "supported"
        and len(relations) == len(evidence_ids)
        and all(item["relation"] == "supported" for item in relations)
        and all(item.get("snapshot") is not None for item in evidence)
    )
    kind = str(claim.get("kind") or "")
    role = "inference" if kind in INFERENCE_KINDS else "evidence_claim"

    alignment: dict[str, object] = {}
    cells: dict[str, dict[str, object]] = {}
    missing: list[str] = []
    key_by_dim: dict[str, str | None] = {}
    unit_info: dict[str, object] | None = None
    for dimension in DIMENSIONS:
        if dimension in SCOPE_DIMENSIONS:
            resolved = _scope_dimension(claim, dimension, evidence_ids)
        else:
            resolved = _field_dimension(claim, dimension)
        if resolved is None:
            alignment[dimension] = None
            cells[dimension] = {"value": None, "evidence_ids": []}
            missing.append(dimension)
            key_by_dim[dimension] = None
            if dimension == "unit":
                unit_info = None
            continue
        alignment[dimension] = resolved["value"]
        cells[dimension] = {
            "value": resolved["value"],
            "evidence_ids": list(resolved["evidence_ids"]),
        }
        key_by_dim[dimension] = str(resolved["key"])
        if dimension == "unit":
            unit_info = _unit_info(resolved["value"])
            key_by_dim[dimension] = (
                str(unit_info["normalized_unit"]) if unit_info is not None else None
            )
    if alignment.get("unit") is None:
        unit_info = None

    result_field, result_status = _select_result(claim)
    result: dict[str, object] | None = None
    result_decimal: Decimal | None = None
    normalized_unit: str | None = None
    if result_field is not None:
        raw_value = result_field["value"]
        field_evidence = list(result_field.get("evidence_ids") or [])
        normalized_value = None
        if unit_info is not None:
            dec = _to_decimal(raw_value)
            if dec is not None:
                result_decimal = dec * unit_info["factor"]
                normalized_value = _json_number(result_decimal)
                normalized_unit = str(unit_info["normalized_unit"])
        result = {
            "field": str(result_field.get("name")),
            "value": raw_value,
            "unit": alignment.get("unit"),
            "normalized_value": normalized_value,
            "normalized_unit": normalized_unit,
            "evidence_ids": field_evidence,
        }
        result_cell = {
            "value": raw_value,
            "unit": alignment.get("unit"),
            "normalized_value": normalized_value,
            "normalized_unit": normalized_unit,
            "evidence_ids": field_evidence,
        }
    else:
        result_cell = {
            "value": None,
            "unit": alignment.get("unit"),
            "normalized_value": None,
            "normalized_unit": None,
            "evidence_ids": [],
        }
    cells["result"] = result_cell

    title = work.get("title") if isinstance(work, Mapping) else None
    # Convenience copies of the selected result (the canonical per-cell data
    # with evidence ids remains under cells["result"]).
    row_value = result.get("value") if result is not None else None
    row_unit = result.get("unit") if result is not None else alignment.get("unit")
    row_normalized = result.get("normalized_value") if result is not None else None
    row_normalized_unit = result.get("normalized_unit") if result is not None else None
    row: dict[str, object] = {
        "claim_id": claim.get("claim_id"),
        "work_id": claim.get("work_id"),
        "work_title": title or "",
        "kind": kind,
        "role": role,
        "proposition": claim.get("proposition"),
        "assessment": effective_assessment,
        "recorded_assessment": recorded_assessment,
        "assessment_reason": claim.get("reason") or "",
        "verified": verified,
        "evidence_ids": evidence_ids,
        "alignment": alignment,
        "missing_dimensions": missing,
        "result": result,
        "result_status": result_status,
        "value": row_value,
        "unit": row_unit,
        "normalized_value": row_normalized,
        "normalized_unit": row_normalized_unit,
        "cells": cells,
        "fields": claim.get("fields") or [],
    }
    meta: dict[str, object] = {
        "row": row,
        "claim_id": row["claim_id"],
        "work_id": row["work_id"],
        "work_title": row["work_title"],
        "kind": kind,
        "role": role,
        "proposition": row["proposition"],
        "assessment": effective_assessment,
        "recorded_assessment": recorded_assessment,
        "verified": verified,
        "evidence_ids": evidence_ids,
        "relations": relations,
        "alignment": alignment,
        "key_by_dim": key_by_dim,
        "missing_dimensions": missing,
        "result": result,
        "result_decimal": result_decimal,
        "normalized_unit": normalized_unit,
        "unit_info": unit_info,
        "result_status": result_status,
        "result_field_evidence_ids": list(result_field.get("evidence_ids") or [])
        if result_field is not None
        else [],
    }
    return row, meta


def _load_work(connection: sqlite3.Connection, work_id: str) -> dict[str, object] | None:
    row = connection.execute(
        "SELECT title, year, work_id FROM works WHERE work_id = ?", (work_id,)
    ).fetchone()
    if row is None:
        return None
    return {"title": row[0], "year": row[1], "work_id": row[2]}


def _result_summary(meta: Mapping[str, object]) -> dict[str, object]:
    result = meta.get("result")
    evidence_ids = list(result.get("evidence_ids") or []) if isinstance(result, Mapping) else []
    return {
        "claim_id": meta["claim_id"],
        "work_id": meta["work_id"],
        "work_title": meta["work_title"],
        "kind": meta["kind"],
        "value": result.get("value") if isinstance(result, Mapping) else None,
        "unit": result.get("unit") if isinstance(result, Mapping) else meta["alignment"].get("unit"),
        "normalized_value": result.get("normalized_value") if isinstance(result, Mapping) else None,
        "normalized_unit": result.get("normalized_unit") if isinstance(result, Mapping) else None,
        "assessment": meta["assessment"],
        "verified": meta["verified"],
        "evidence_ids": evidence_ids,
        "result_status": meta["result_status"],
    }


def _pair_reasons(left: Mapping[str, object], right: Mapping[str, object]) -> list[dict[str, object]]:
    reasons: list[dict[str, object]] = []
    left_key = left["key_by_dim"]
    right_key = right["key_by_dim"]
    for dimension in DIMENSIONS:
        lv = left_key[dimension]
        rv = right_key[dimension]
        if lv is None and rv is None:
            for side in (left, right):
                reasons.append(
                    {
                        "code": "missing_dimension",
                        "dimension": dimension,
                        "claim_ids": [side["claim_id"]],
                        "message": "Claim %s has no value for alignment dimension %s."
                        % (side["claim_id"], dimension),
                    }
                )
            continue
        if lv is None:
            reasons.append(
                {
                    "code": "missing_dimension",
                    "dimension": dimension,
                    "claim_ids": [left["claim_id"]],
                    "message": "Claim %s has no value for alignment dimension %s."
                    % (left["claim_id"], dimension),
                }
            )
            continue
        if rv is None:
            reasons.append(
                {
                    "code": "missing_dimension",
                    "dimension": dimension,
                    "claim_ids": [right["claim_id"]],
                    "message": "Claim %s has no value for alignment dimension %s."
                    % (right["claim_id"], dimension),
                }
            )
            continue
        if lv != rv:
            reasons.append(
                {
                    "code": "dimension_mismatch",
                    "dimension": dimension,
                    "claim_ids": [left["claim_id"], right["claim_id"]],
                    "values": {
                        str(left["claim_id"]): left["alignment"].get(dimension),
                        str(right["claim_id"]): right["alignment"].get(dimension),
                    },
                    "message": "Alignment dimension %s differs between the two claims." % dimension,
                }
            )
    for side in (left, right):
        if side["result_status"] != "reported" and side["result"] is None:
            code = side["result_status"]
            reasons.append(
                {
                    "code": code,
                    "dimension": "result",
                    "claim_ids": [side["claim_id"]],
                    "message": "Claim %s has no uniquely selectable numeric result (%s)."
                    % (side["claim_id"], code),
                }
            )
    return reasons


def _delta(left: Mapping[str, object], right: Mapping[str, object]) -> dict[str, object]:
    difference = right["result_decimal"] - left["result_decimal"]
    normalized_unit = left["normalized_unit"]
    pct_points = None
    if normalized_unit == "proportion":
        pct_points = _json_number(difference * Decimal("100"))
    return {
        "from_claim_id": left["claim_id"],
        "to_claim_id": right["claim_id"],
        "delta": _json_number(difference),
        "unit": normalized_unit,
        "delta_percentage_points": pct_points,
        "from_value": left["result"]["value"] if left.get("result") else None,
        "to_value": right["result"]["value"] if right.get("result") else None,
        "from_unit": left["alignment"].get("unit"),
        "to_unit": right["alignment"].get("unit"),
        "evidence_ids": sorted(set(left["evidence_ids"]) | set(right["evidence_ids"])),
    }


def _group_id(index: int) -> str:
    return "comparison-group-%d" % index


def _compare_records(records: Sequence[tuple[dict[str, object], dict[str, object]]]):
    metas = [meta for _row, meta in records]
    evidence_metas = [meta for meta in metas if meta["role"] != "inference"]
    comparisons: list[dict[str, object]] = []
    index = 0
    for left_pos in range(len(evidence_metas)):
        for right_pos in range(left_pos + 1, len(evidence_metas)):
            index += 1
            left = evidence_metas[left_pos]
            right = evidence_metas[right_pos]
            reasons = _pair_reasons(left, right)
            comparable = not reasons
            deltas: list[dict[str, object]] = []
            conflict = False
            if comparable:
                deltas.append(_delta(left, right))
                conflict = left["result_decimal"] != right["result_decimal"]
            comparisons.append(
                {
                    "comparison_id": "comparison-%d" % index,
                    "claim_ids": [left["claim_id"], right["claim_id"]],
                    "comparable": comparable,
                    "conflict": conflict,
                    "reasons": reasons,
                    "results": [_result_summary(left), _result_summary(right)],
                    "deltas": deltas,
                    "evidence_ids": sorted(set(left["evidence_ids"]) | set(right["evidence_ids"])),
                }
            )

    grouped: dict[tuple[object, ...], list[dict[str, object]]] = defaultdict(list)
    for meta in evidence_metas:
        if (
            meta["missing_dimensions"]
            or meta["result_status"] != "reported"
            or meta["result_decimal"] is None
            or meta["normalized_unit"] is None
        ):
            continue
        key = tuple(meta["key_by_dim"][dimension] for dimension in DIMENSIONS)
        grouped[key].append(meta)

    groups: list[dict[str, object]] = []
    conflicts: list[dict[str, object]] = []
    for key in sorted(grouped):
        members = sorted(grouped[key], key=lambda item: str(item["claim_id"]))
        if len(members) < 2:
            continue
        values = {member["result_decimal"] for member in members}
        status = "conflict" if len(values) > 1 else "consistent"
        group_deltas: list[dict[str, object]] = []
        for left_pos in range(len(members)):
            for right_pos in range(left_pos + 1, len(members)):
                group_deltas.append(_delta(members[left_pos], members[right_pos]))
        first = members[0]
        alignment = dict(first["alignment"])
        units = sorted(
            {
                str(member["alignment"].get("unit"))
                for member in members
                if member["alignment"].get("unit") is not None
            }
        )
        group_id = _group_id(len(groups) + 1)
        group = {
            "group_id": group_id,
            "alignment": alignment,
            "units": units,
            "normalized_unit": first["normalized_unit"],
            "claim_ids": [member["claim_id"] for member in members],
            "status": status,
            "conflict": status == "conflict",
            "claims": [_result_summary(member) for member in members],
            "deltas": group_deltas,
            "evidence_ids": sorted(
                {evidence_id for member in members for evidence_id in member["evidence_ids"]}
            ),
        }
        groups.append(group)
        if status == "conflict":
            conflicts.append(
                {
                    "conflict_id": "conflict-%d" % len(conflicts),
                    "group_id": group_id,
                    "alignment": alignment,
                    "units": units,
                    "normalized_unit": first["normalized_unit"],
                    "claim_ids": list(group["claim_ids"]),
                    "results": [_result_summary(member) for member in members],
                    "deltas": group_deltas,
                    "evidence_ids": list(group["evidence_ids"]),
                    "status": "unresolved",
                    "message": (
                        "Conflicting reported results are preserved in their original units; "
                        "no averaging, pooling, winner selection or merged estimate is applied."
                    ),
                }
            )

    counter_evidence: list[dict[str, object]] = []
    insufficient_evidence: list[dict[str, object]] = []
    inferences: list[dict[str, object]] = []
    for meta in metas:
        relations = meta["relations"]
        if meta["assessment"] in ("contradicted", "mixed") or any(
            item["relation"] == "contradicted" for item in relations
        ):
            counter_evidence.append(
                {
                    "claim_id": meta["claim_id"],
                    "work_id": meta["work_id"],
                    "work_title": meta["work_title"],
                    "kind": meta["kind"],
                    "proposition": meta["proposition"],
                    "assessment": meta["assessment"],
                    "reason": meta["row"]["assessment_reason"],
                    "evidence_ids": list(meta["evidence_ids"]),
                    "contradicted_evidence": [
                        dict(item) for item in relations if item["relation"] == "contradicted"
                    ],
                    "evidence_relations": list(relations),
                }
            )
        if meta["assessment"] in ("insufficient", "unverified") or not meta["evidence_ids"]:
            insufficient_evidence.append(
                {
                    "claim_id": meta["claim_id"],
                    "work_id": meta["work_id"],
                    "work_title": meta["work_title"],
                    "kind": meta["kind"],
                    "assessment": meta["assessment"],
                    "reason": meta["row"]["assessment_reason"],
                    "evidence_ids": list(meta["evidence_ids"]),
                }
            )
        if meta["role"] == "inference":
            inferences.append(
                {
                    "claim_id": meta["claim_id"],
                    "work_id": meta["work_id"],
                    "work_title": meta["work_title"],
                    "kind": meta["kind"],
                    "proposition": meta["proposition"],
                    "alignment": dict(meta["alignment"]),
                    "assessment": meta["assessment"],
                    "verified": meta["verified"],
                    "reason": meta["row"]["assessment_reason"],
                    "evidence_ids": list(meta["evidence_ids"]),
                    "evidence_relations": list(relations),
                }
            )

    gaps: list[dict[str, object]] = []
    for meta in metas:
        if meta["role"] != "inference":
            for dimension in meta["missing_dimensions"]:
                gaps.append(
                    {
                        "code": "missing_dimension",
                        "claim_id": meta["claim_id"],
                        "dimension": dimension,
                        "message": "Claim %s has no value for alignment dimension %s; it is incomparable."
                        % (meta["claim_id"], dimension),
                    }
                )
            if meta["result_status"] != "reported":
                gaps.append(
                    {
                        "code": meta["result_status"],
                        "claim_id": meta["claim_id"],
                        "message": "Claim %s has no uniquely selectable numeric result (%s)."
                        % (meta["claim_id"], meta["result_status"]),
                    }
                )
        if not meta["evidence_ids"]:
            gaps.append(
                {
                    "code": "missing_evidence",
                    "claim_id": meta["claim_id"],
                    "message": "Claim %s cites no evidence and is never reported as verified."
                    % meta["claim_id"],
                }
            )
        if meta["assessment"] in ("insufficient", "unverified"):
            gaps.append(
                {
                    "code": "insufficient_evidence",
                    "claim_id": meta["claim_id"],
                    "assessment": meta["assessment"],
                    "message": "Claim %s has assessment %s and does not establish a result."
                    % (meta["claim_id"], meta["assessment"]),
                }
            )
    for conflict in conflicts:
        gaps.append(
            {
                "code": "unresolved_conflict",
                "group_id": conflict["group_id"],
                "claim_ids": list(conflict["claim_ids"]),
                "message": "Comparable claims report differing values; original results are preserved.",
            }
        )
    if not any(item["comparable"] for item in comparisons):
        gaps.append(
            {
                "code": "no_comparable_pair",
                "message": (
                    "No comparable pair exists among the explicitly selected claims. "
                    "This does not establish that the literature has no comparable result."
                ),
            }
        )
    return comparisons, groups, conflicts, counter_evidence, insufficient_evidence, inferences, gaps


def _normalise_claim_ids(claim_ids: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    cleaned: list[str] = []
    for raw in claim_ids:
        text = str(raw).strip()
        if not text or text in seen:
            continue
        seen.add(text)
        cleaned.append(text)
    if not cleaned:
        raise ArleError("invalid_claims", "Provide at least one non-empty claim id via --claims.")
    return sorted(cleaned)


def compare_claims(
    connection: sqlite3.Connection,
    claim_ids: Sequence[str],
    question: str,
) -> dict[str, object]:
    """Build the read-only T16 comparison report plus conditional synthesis.

    claim_ids are deduplicated and sorted by claim id, making output byte-for-
    byte deterministic for the same database content.  Missing claim ids raise
    claim_not_found.  No table or file is written.
    """
    if not isinstance(question, str) or not question.strip():
        raise ArleError("invalid_question", "Provide a non-empty --question for the comparison.")
    cleaned_question = question.strip()
    wanted = _normalise_claim_ids(claim_ids)
    records: list[tuple[dict[str, object], dict[str, object]]] = []
    for claim_id in wanted:
        detail = get_claim(connection, claim_id)
        work = _load_work(connection, str(detail["claim"]["work_id"]))
        records.append(_build_record(detail, work))
    rows = [row for row, _meta in records]
    comparisons, groups, conflicts, counter, insufficient, inferences, gaps = _compare_records(records)
    data: dict[str, object] = {
        "contract_version": CONTRACT_VERSION,
        "question": cleaned_question,
        "dimensions": list(DIMENSIONS),
        "matrix": {"columns": list(DIMENSIONS) + ["result"], "rows": rows},
        "comparisons": comparisons,
        "comparison_groups": groups,
        "conflicts": conflicts,
        "counter_evidence": counter,
        "insufficient_evidence": insufficient,
        "inferences": inferences,
        "gaps": gaps,
    }
    # Imported lazily so synthesize.py can consume this plain report shape
    # without importing compare.py.
    from .synthesize import build_synthesis, render_markdown

    data["synthesis"] = build_synthesis(cleaned_question, data)
    data["markdown"] = render_markdown(cleaned_question, data)
    return data


__all__ = [
    "CONTRACT_VERSION",
    "DIMENSIONS",
    "FIELD_DIMENSIONS",
    "INFERENCE_KINDS",
    "SCOPE_DIMENSIONS",
    "compare_claims",
]
