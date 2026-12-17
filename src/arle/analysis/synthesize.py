"""Deterministic, conditional synthesis and Markdown rendering for T16.

This module does not call a model and does not decide whether evidence supports
a claim.  It renders the comparison report conservatively: every comparative
sentence states its conditions, keeps conflicting original results, labels
inferences separately, and never averages, pools or selects a winner.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence

LIMITATIONS = (
    "Scope is limited to the explicitly selected persisted claims; the question frames the report and does not filter, rank or retrieve other claims.",
    "Comparability requires all nine dimensions (dataset, split, metric, unit, budget, model, version, baseline, task) to be present and equal; percent and proportion are the only deterministically convertible units.",
    "Deltas are arithmetic differences after unit normalization; no averaging (no average or pooled estimate), significance test, causal claim or winner selection is performed.",
    "Assessments are copied from persisted T15 verification and become unverified when evidence ids are absent; a verified flag means only that the stored supported verdict cites evidence and supporting relations, not that this command re-verified semantics.",
    "Inference-kind claims are labelled separately and excluded from comparison groups and deltas.",
)


def _collapse(text: object) -> str:
    return " ".join(str(text).split())


def _unique_sorted(values: Sequence[object]) -> list[str]:
    result: list[str] = []
    for value in values:
        if value is None:
            continue
        text = str(value)
        if text not in result:
            result.append(text)
    return sorted(result)


def _numbered(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return "missing"
    return str(value)


def _value_with_unit(value: object, unit: object) -> str:
    if value is None:
        return "missing"
    if unit is None or unit == "":
        return _numbered(value)
    if unit == "%":
        return "%s%%" % _numbered(value)
    return "%s %s" % (_numbered(value), unit)


def _result_cell_text(cell: Mapping[str, object]) -> str:
    value = cell.get("value")
    if value is None:
        return "missing"
    text = _value_with_unit(value, cell.get("unit"))
    normalized = cell.get("normalized_value")
    normalized_unit = cell.get("normalized_unit")
    if normalized is not None and (
        normalized != value or normalized_unit != cell.get("unit")
    ):
        text += " (normalized %s %s)" % (_numbered(normalized), normalized_unit)
    return text


def _evidence_ids_text(ids: Sequence[object]) -> str:
    cleaned = _unique_sorted(ids)
    return ", ".join(cleaned) if cleaned else "none"


def _signed_number(value: object) -> str:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
        return "+" + str(value)
    return str(value)


def _delta_text(delta: Mapping[str, object]) -> str:
    text = "%s -> %s: %s %s" % (
        delta.get("from_claim_id"),
        delta.get("to_claim_id"),
        _signed_number(delta.get("delta")),
        delta.get("unit"),
    )
    points = delta.get("delta_percentage_points")
    if points is not None:
        text += " (%s percentage points)" % _signed_number(points)
    return text


def _conditions_for_group(group: Mapping[str, object]) -> dict[str, object]:
    alignment = group.get("alignment") or {}
    conditions = {str(key): value for key, value in alignment.items()}
    conditions["normalized_unit"] = group.get("normalized_unit")
    conditions["units"] = list(group.get("units") or [])
    return conditions


def _conditions_text(conditions: Mapping[str, object] | None) -> str:
    if not conditions:
        return "no complete condition set"
    bits: list[str] = []
    for key, value in conditions.items():
        if key == "units":
            continue
        if value is None:
            continue
        bits.append("%s=%s" % (key, _numbered(value)))
    return ", ".join(bits)


def _claim_phrase(result: Mapping[str, object]) -> str:
    title = result.get("work_title") or result.get("work_id") or "work"
    return "%s [claim %s; assessment %s; evidence: %s]" % (
        title,
        result.get("claim_id"),
        result.get("assessment"),
        _evidence_ids_text(result.get("evidence_ids") or []),
    )


def _statement(
    statements: list[dict[str, object]],
    *,
    kind: str,
    text: str,
    claim_ids: Sequence[object] = (),
    evidence_ids: Sequence[object] = (),
    conditions: Mapping[str, object] | None = None,
    inference: bool = False,
) -> None:
    statements.append(
        {
            "statement_id": "S%d" % (len(statements) + 1),
            "type": kind,
            "text": text,
            "conditions": dict(conditions) if conditions is not None else None,
            "claim_ids": _unique_sorted(claim_ids),
            "evidence_ids": _unique_sorted(evidence_ids),
            "inference": inference,
        }
    )


def build_synthesis(question: str, analysis: Mapping[str, object]) -> dict[str, object]:
    """Turn a comparison report into conditional statements.

    No external state or model is consulted.  Inferences are statements with
    inference=True and are never used to compute a comparison or delta.
    """
    groups = list(analysis.get("comparison_groups") or [])
    statements: list[dict[str, object]] = []

    for group in groups:
        conditions = _conditions_for_group(group)
        claims = list(group.get("claims") or [])
        claim_bits = "; ".join(
            "%s reports %s" % (_claim_phrase(item), _value_with_unit(item.get("value"), item.get("unit")))
            for item in claims
        )
        delta_bits = "; ".join(_delta_text(item) for item in group.get("deltas") or [])
        condition_text = _conditions_text(conditions)
        if group.get("status") == "conflict":
            text = (
                "Conditional on %s: %d comparable reported results differ: %s. "
                "Pairwise deltas (to minus from): %s. Original results are preserved; "
                "no averaging, pooling or winner is chosen."
                % (condition_text, len(claims), claim_bits, delta_bits or "none")
            )
            kind = "conditional_conflict"
        else:
            text = (
                "Conditional on %s: %d comparable reported results agree after unit "
                "normalization at %s %s: %s. No difference is reported under these conditions."
                % (
                    condition_text,
                    len(claims),
                    _numbered(claims[0].get("normalized_value") if claims else None),
                    (claims[0].get("normalized_unit") if claims else None) or "",
                    claim_bits,
                )
            )
            kind = "conditional_comparison"
        _statement(
            statements,
            kind=kind,
            text=text,
            claim_ids=group.get("claim_ids") or [],
            evidence_ids=group.get("evidence_ids") or [],
            conditions=conditions,
            inference=False,
        )

    if not groups:
        _statement(
            statements,
            kind="gap",
            text=(
                "No comparable evidence pair exists among the explicitly selected persisted "
                "claims. The comparison matrix records the missing or differing conditions; "
                "this limited selection is not evidence that no comparable result exists in the literature."
            ),
            inference=False,
        )

    for item in analysis.get("counter_evidence") or []:
        relation_bits = "; ".join(
            "%s=%s (%s)" % (
                relation.get("evidence_id"),
                relation.get("relation"),
                _collapse(relation.get("reason") or ""),
            )
            for relation in item.get("contradicted_evidence") or []
        )
        _statement(
            statements,
            kind="counter_evidence",
            text=(
                "Counter-evidence is preserved for %s [%s], assessment %s: %s."
                % (
                    item.get("work_title") or item.get("work_id"),
                    item.get("claim_id"),
                    item.get("assessment"),
                    relation_bits or _collapse(item.get("reason") or "no reason recorded"),
                )
            ),
            claim_ids=[item.get("claim_id")],
            evidence_ids=item.get("evidence_ids") or [],
            inference=False,
        )

    for item in analysis.get("insufficient_evidence") or []:
        _statement(
            statements,
            kind="insufficient_evidence",
            text=(
                "Insufficient or unverified evidence is preserved for %s [%s]: assessment %s; "
                "reason: %s; evidence: %s."
                % (
                    item.get("work_title") or item.get("work_id"),
                    item.get("claim_id"),
                    item.get("assessment"),
                    _collapse(item.get("reason") or "no reason recorded"),
                    _evidence_ids_text(item.get("evidence_ids") or []),
                )
            ),
            claim_ids=[item.get("claim_id")],
            evidence_ids=item.get("evidence_ids") or [],
            inference=False,
        )

    for item in analysis.get("inferences") or []:
        _statement(
            statements,
            kind="inference",
            text=(
                "Inference (not an empirical result) from %s [%s, kind %s]: %s "
                "assessment %s; evidence: %s. It is excluded from comparison groups and deltas."
                % (
                    item.get("work_title") or item.get("work_id"),
                    item.get("claim_id"),
                    item.get("kind"),
                    _collapse(item.get("proposition") or ""),
                    item.get("assessment"),
                    _evidence_ids_text(item.get("evidence_ids") or []),
                )
            ),
            claim_ids=[item.get("claim_id")],
            evidence_ids=item.get("evidence_ids") or [],
            inference=True,
        )

    gaps = list(analysis.get("gaps") or [])
    if gaps:
        bits = []
        for gap in gaps:
            detail = gap.get("dimension") or gap.get("claim_id") or gap.get("group_id") or ""
            bits.append("%s%s" % (gap.get("code"), (" " + str(detail)) if detail else ""))
        _statement(
            statements,
            kind="gap",
            text="Recorded evidence gaps: %s." % "; ".join(bits),
            inference=False,
        )

    if any(group.get("status") == "conflict" for group in groups):
        status = "conditional_conflict"
    elif groups:
        status = "conditional_agreement"
    else:
        status = "no_comparable_claims"

    return {
        "question": question,
        "status": status,
        "scope": (
            "Only the explicitly selected persisted claims are in scope. The question frames "
            "this deterministic report; it is not used to filter, rank or retrieve claims."
        ),
        "statements": statements,
        "limitations": list(LIMITATIONS),
        "inference_claim_ids": [item.get("claim_id") for item in analysis.get("inferences") or []],
        "counter_evidence_claim_ids": [
            item.get("claim_id") for item in analysis.get("counter_evidence") or []
        ],
        "insufficient_evidence_claim_ids": [
            item.get("claim_id") for item in analysis.get("insufficient_evidence") or []
        ],
        "gap_count": len(gaps),
    }


def _md_escape(value: object) -> str:
    return _collapse(value).replace("|", "\\|")


def _cell(value: object, evidence_ids: Sequence[object]) -> str:
    return "%s (ev: %s)" % (_md_escape(value), _evidence_ids_text(evidence_ids))


def _markdown_matrix(analysis: Mapping[str, object]) -> list[str]:
    dimensions = [str(item) for item in analysis.get("dimensions") or []]
    headings = ["Claim", "Work", "Kind"] + [item.replace("_", " ").title() for item in dimensions] + [
        "Result",
        "Assessment",
    ]
    lines = [
        "| " + " | ".join(headings) + " |",
        "| " + " | ".join("---" for _ in headings) + " |",
    ]
    for row in analysis.get("matrix", {}).get("rows", []):
        cells = row.get("cells") or {}
        values = [
            "`" + str(row.get("claim_id")) + "`",
            _cell(row.get("work_title") or row.get("work_id"), row.get("evidence_ids") or []),
            _md_escape(row.get("kind")),
        ]
        for dimension in dimensions:
            cell = cells.get(dimension) or {}
            values.append(_cell(cell.get("value") if cell.get("value") is not None else "missing", cell.get("evidence_ids") or []))
        result_cell = cells.get("result") or {}
        values.append(
            _cell(_result_cell_text(result_cell), result_cell.get("evidence_ids") or [])
        )
        values.append(
            _cell(
                "%s (verified=%s)"
                % (row.get("assessment"), str(bool(row.get("verified"))).lower()),
                row.get("evidence_ids") or [],
            )
        )
        lines.append("| " + " | ".join(values) + " |")
    return lines


def _bullets(items: Sequence[str]) -> list[str]:
    if not items:
        return ["_None._"]
    return ["- " + item for item in items]


def render_markdown(question: str, analysis: Mapping[str, object]) -> str:
    """Render the same comparison with evidence ids per cell in Markdown."""
    lines: list[str] = [
        "# Conditional comparison",
        "",
        "- **Question:** " + _md_escape(question),
        "- **Contract:** " + str(analysis.get("contract_version", "")),
        "- **Scope:** Only the explicitly selected persisted claims are in scope; the question frames the report and does not filter or retrieve claims.",
        "",
        "## Comparison matrix",
        "",
        "Every data cell ends with its evidence ids (ev: ...); ev: none means no evidence was attached to that cell. Claim and Work identify the source row.",
        "",
    ]
    lines.extend(_markdown_matrix(analysis))
    lines.extend(["", "## Conditional synthesis", ""])
    synthesis = analysis.get("synthesis") or {}
    for statement in synthesis.get("statements") or []:
        lines.append(
            "- **%s** (%s%s): %s"
            % (
                statement.get("statement_id"),
                statement.get("type"),
                "; inference" if statement.get("inference") else "",
                _md_escape(statement.get("text", "")),
            )
        )
    if not synthesis.get("statements"):
        lines.append("_None._")

    lines.extend(["", "## Comparable deltas", ""])
    delta_lines: list[str] = []
    for comparison in analysis.get("comparisons") or []:
        if not comparison.get("comparable"):
            continue
        for delta in comparison.get("deltas") or []:
            delta_lines.append("%s; evidence: %s" % (_delta_text(delta), _evidence_ids_text(delta.get("evidence_ids") or [])))
    lines.extend(_bullets(delta_lines))

    lines.extend(["", "## Conflicts", ""])
    conflict_lines: list[str] = []
    for conflict in analysis.get("conflicts") or []:
        results = "; ".join(
            "%s [%s]: %s (assessment %s; evidence %s)"
            % (
                item.get("work_title") or item.get("work_id"),
                item.get("claim_id"),
                _value_with_unit(item.get("value"), item.get("unit")),
                item.get("assessment"),
                _evidence_ids_text(item.get("evidence_ids") or []),
            )
            for item in conflict.get("results") or []
        )
        conflict_lines.append(
            "%s — %s. Status: %s. Exact deltas: %s. No averaging or winner is chosen."
            % (
                conflict.get("conflict_id"),
                results,
                conflict.get("status"),
                "; ".join(_delta_text(item) for item in conflict.get("deltas") or []),
            )
        )
    lines.extend(_bullets(conflict_lines))

    lines.extend(["", "## Incomparable comparisons", ""])
    incomparable_lines: list[str] = []
    for comparison in analysis.get("comparisons") or []:
        if comparison.get("comparable"):
            continue
        reasons = "; ".join(
            "%s%s: %s"
            % (
                reason.get("code"),
                (" [" + str(reason.get("dimension")) + "]") if reason.get("dimension") else "",
                _collapse(reason.get("message") or ""),
            )
            for reason in comparison.get("reasons") or []
        )
        incomparable_lines.append(
            "%s — %s. Original results are preserved; no delta is computed."
            % (
                " vs ".join(str(item) for item in comparison.get("claim_ids") or []),
                reasons or "not comparable",
            )
        )
    lines.extend(_bullets(incomparable_lines))

    lines.extend(["", "## Counter-evidence", ""])
    counter_lines: list[str] = []
    for item in analysis.get("counter_evidence") or []:
        relations = "; ".join(
            "%s=%s: %s" % (relation.get("evidence_id"), relation.get("relation"), _collapse(relation.get("reason") or ""))
            for relation in item.get("contradicted_evidence") or []
        )
        counter_lines.append(
            "%s / %s — assessment %s; evidence: %s; %s"
            % (
                item.get("claim_id"),
                item.get("work_title") or item.get("work_id"),
                item.get("assessment"),
                _evidence_ids_text(item.get("evidence_ids") or []),
                relations or _collapse(item.get("reason") or ""),
            )
        )
    lines.extend(_bullets(counter_lines))

    lines.extend(["", "## Insufficient evidence", ""])
    insufficient_lines: list[str] = []
    for item in analysis.get("insufficient_evidence") or []:
        insufficient_lines.append(
            "%s / %s — assessment %s; reason: %s; evidence: %s"
            % (
                item.get("claim_id"),
                item.get("work_title") or item.get("work_id"),
                item.get("assessment"),
                _collapse(item.get("reason") or ""),
                _evidence_ids_text(item.get("evidence_ids") or []),
            )
        )
    lines.extend(_bullets(insufficient_lines))

    lines.extend(["", "## Inference (not empirical evidence)", ""])
    inference_lines: list[str] = []
    for item in analysis.get("inferences") or []:
        inference_lines.append(
            "%s / %s — kind %s, assessment %s; proposition: %s; evidence: %s. Excluded from comparison groups and deltas."
            % (
                item.get("claim_id"),
                item.get("work_title") or item.get("work_id"),
                item.get("kind"),
                item.get("assessment"),
                _collapse(item.get("proposition") or ""),
                _evidence_ids_text(item.get("evidence_ids") or []),
            )
        )
    lines.extend(_bullets(inference_lines))

    lines.extend(["", "## Gaps", ""])
    gap_lines: list[str] = []
    for gap in analysis.get("gaps") or []:
        detail = gap.get("dimension") or gap.get("claim_id") or gap.get("group_id") or ""
        gap_lines.append(
            "%s%s — %s"
            % (
                gap.get("code"),
                (" / " + str(detail)) if detail else "",
                _collapse(gap.get("message") or ""),
            )
        )
    lines.extend(_bullets(gap_lines))

    lines.extend(["", "## Limitations", ""])
    lines.extend(_bullets([_md_escape(item) for item in synthesis.get("limitations") or LIMITATIONS]))
    lines.append("")
    return "\n".join(lines)


__all__ = ["LIMITATIONS", "build_synthesis", "render_markdown"]
