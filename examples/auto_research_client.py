#!/usr/bin/env python3
"""Independent Auto Research client for ARLE evidence packages (T21).

The client is a separate process that speaks to an ARLE MCP stdio server with
the official Python MCP SDK.  It imports only the standard library and the
optional `mcp` package: it never imports `arle`, never reads Git or PDF
files and never runs a real experiment.

It performs the fixed flow search_papers -> research -> get_run, checks that
the returned evidence package is internally backlinked, and writes a
machine-readable brief with claims, citations, related-work candidates,
baseline candidates, open questions and an explicit evidence status.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

REPORT_SCHEMA_VERSION = "1.0"
REPORT_KIND = "arle-auto-research-client-report-v1"
PACKAGE_SCHEMA_VERSION = "1.0"
REQUIRED_TOOLS = ("search_papers", "research", "get_run")
PACKAGE_KEYS = (
    "schema_version",
    "run_id",
    "question",
    "corpus_snapshot",
    "papers",
    "claims",
    "evidence",
    "comparisons",
    "citations",
    "open_questions",
    "search_protocol",
    "execution",
)
STOP_REASONS = {"completed", "insufficient_evidence", "budget_exhausted", "provider_error"}
SEARCH_STOPWORDS = frozenset(
    """
    a an and are as at be been being but by can could did do does for from had
    has have how in into is it its may might of on or our over report reports
    reported should so than that the their them then there these they this those
    to under use used uses using versus vs was we were what when where which
    who whom why will with would your
    """.split()
)


def _canonical_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _canonical_sha256(value: object) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _add_error(errors: list[dict[str, str]], code: str, path: str, message: str) -> None:
    errors.append({"code": code, "path": path, "message": message})


def _index_by_id(
    items: list[Any], id_key: str, errors: list[dict[str, str]], list_path: str
) -> dict[str, dict[str, Any]]:
    index: dict[str, dict[str, Any]] = {}
    for position, item in enumerate(items):
        path = "%s[%d]" % (list_path, position)
        if not isinstance(item, dict):
            _add_error(errors, "invalid_entry", path, "%s entry must be an object" % id_key)
            continue
        value = item.get(id_key)
        if not isinstance(value, str) or not value:
            _add_error(errors, "missing_id", "%s.%s" % (path, id_key), "missing %s" % id_key)
            continue
        if value in index:
            _add_error(
                errors,
                "duplicate_id",
                "%s.%s" % (path, id_key),
                "duplicate %s %r" % (id_key, value),
            )
            continue
        index[value] = item
    return index


def _string_ids(
    entry: Mapping[str, Any], key: str, errors: list[dict[str, str]], path: str
) -> list[str]:
    value = entry.get(key)
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        _add_error(errors, "invalid_id_list", "%s.%s" % (path, key), "%s must be a list of strings" % key)
        return []
    return value


def verify_package(
    package: object, get_run_data: object, *, question: str | None = None
) -> dict[str, Any]:
    """Check schema, reference backlinks, get_run round-trip and artifact hashes.

    Every error is a `{code, path, message}` record.  The function never
    raises for malformed package data; callers decide what to do with `ok`.
    """
    errors: list[dict[str, str]] = []
    checked: dict[str, Any] = {
        "claims": 0,
        "evidence": 0,
        "citations": 0,
        "papers": 0,
        "open_questions": 0,
        "get_run_round_trip": False,
        "artifact_hashes": 0,
    }
    if not isinstance(package, dict):
        _add_error(errors, "package_not_object", "package", "the evidence package must be a JSON object")
        return {"ok": False, "errors": errors, "checked": checked}

    for key in PACKAGE_KEYS:
        if key not in package:
            _add_error(errors, "missing_package_field", "package.%s" % key, "missing evidence package field %r" % key)
    if package.get("schema_version") != PACKAGE_SCHEMA_VERSION:
        _add_error(
            errors,
            "unsupported_schema_version",
            "package.schema_version",
            "expected evidence package schema_version %r" % PACKAGE_SCHEMA_VERSION,
        )
    run_id = package.get("run_id")
    if not isinstance(run_id, str) or not run_id:
        _add_error(errors, "run_id_missing", "package.run_id", "the evidence package needs a non-empty run_id")
    package_question = package.get("question")
    if not isinstance(package_question, str) or not package_question.strip():
        _add_error(errors, "question_missing", "package.question", "the evidence package needs a non-empty question")
    elif question is not None and package_question != question.strip():
        _add_error(
            errors,
            "question_mismatch",
            "package.question",
            "the evidence package question does not equal the requested question",
        )

    def _list(key: str) -> list[Any]:
        value = package.get(key)
        if not isinstance(value, list):
            _add_error(errors, "package_field_not_list", "package.%s" % key, "%s must be a list" % key)
            return []
        return value

    papers = _list("papers")
    claims = _list("claims")
    evidence = _list("evidence")
    citations = _list("citations")
    open_questions = _list("open_questions")
    checked.update(
        claims=len(claims),
        evidence=len(evidence),
        citations=len(citations),
        papers=len(papers),
        open_questions=len(open_questions),
    )

    claim_index = _index_by_id(claims, "claim_id", errors, "package.claims")
    evidence_index = _index_by_id(evidence, "evidence_id", errors, "package.evidence")
    paper_index = _index_by_id(papers, "work_id", errors, "package.papers")

    for position, claim in enumerate(claims):
        if not isinstance(claim, dict):
            continue
        path = "package.claims[%d]" % position
        claim_id = claim.get("claim_id")
        if not isinstance(claim_id, str) or not claim_id:
            continue
        work_id = claim.get("work_id")
        if not isinstance(work_id, str) or work_id not in paper_index:
            _add_error(errors, "claim_work_missing", path + ".work_id", "claim %s points to a Work absent from package.papers" % claim_id)
        for evidence_id in _string_ids(claim, "evidence_ids", errors, path):
            evidence_item = evidence_index.get(evidence_id)
            if evidence_item is None:
                _add_error(
                    errors,
                    "claim_evidence_missing",
                    path + ".evidence_ids",
                    "claim %s cites evidence %s that is absent from package.evidence" % (claim_id, evidence_id),
                )
            elif claim_id not in (evidence_item.get("claim_ids") or []):
                _add_error(
                    errors,
                    "evidence_claim_backlink_missing",
                    "package.evidence[%s].claim_ids" % evidence_id,
                    "evidence %s does not list claim %s in claim_ids" % (evidence_id, claim_id),
                )
        for relation in claim.get("relations") or []:
            if isinstance(relation, dict):
                related_id = relation.get("evidence_id")
                if isinstance(related_id, str) and related_id not in evidence_index:
                    _add_error(
                        errors,
                        "claim_relation_evidence_missing",
                        path + ".relations",
                        "claim %s relation points to missing evidence %s" % (claim_id, related_id),
                    )
        for check in claim.get("checks") or []:
            if isinstance(check, dict):
                checked_id = check.get("evidence_id")
                if isinstance(checked_id, str) and checked_id not in evidence_index:
                    _add_error(
                        errors,
                        "claim_check_evidence_missing",
                        path + ".checks",
                        "claim %s check points to missing evidence %s" % (claim_id, checked_id),
                    )
        for field in claim.get("fields") or []:
            if not isinstance(field, dict):
                continue
            for field_evidence_id in field.get("evidence_ids") or []:
                if isinstance(field_evidence_id, str) and field_evidence_id not in evidence_index:
                    _add_error(
                        errors,
                        "claim_field_evidence_missing",
                        path + ".fields",
                        "claim %s field points to missing evidence %s" % (claim_id, field_evidence_id),
                    )

    for position, evidence_item in enumerate(evidence):
        if not isinstance(evidence_item, dict):
            continue
        path = "package.evidence[%d]" % position
        evidence_id = evidence_item.get("evidence_id")
        if not isinstance(evidence_id, str) or not evidence_id:
            continue
        work_id = evidence_item.get("work_id")
        if not isinstance(work_id, str) or work_id not in paper_index:
            _add_error(errors, "evidence_work_missing", path + ".work_id", "evidence %s points to a Work absent from package.papers" % evidence_id)
        for claim_id in _string_ids(evidence_item, "claim_ids", errors, path):
            claim = claim_index.get(claim_id)
            if claim is None:
                _add_error(
                    errors,
                    "evidence_claim_missing",
                    path + ".claim_ids",
                    "evidence %s lists claim %s that is absent from package.claims" % (evidence_id, claim_id),
                )
                continue
            if evidence_id in (claim.get("evidence_ids") or []):
                if claim.get("work_id") != work_id:
                    _add_error(
                        errors,
                        "evidence_claim_work_mismatch",
                        path + ".claim_ids",
                        "evidence %s and claim %s name different Works" % (evidence_id, claim_id),
                    )
            else:
                _add_error(
                    errors,
                    "claim_evidence_backlink_missing",
                    "package.claims[%s].evidence_ids" % claim_id,
                    "claim %s does not list evidence %s in evidence_ids" % (claim_id, evidence_id),
                )

    for position, citation in enumerate(citations):
        if not isinstance(citation, dict):
            continue
        path = "package.citations[%d]" % position
        citekey = citation.get("citekey")
        if not isinstance(citekey, str) or not citekey.strip():
            _add_error(errors, "citation_citekey_missing", path + ".citekey", "citation needs a non-empty citekey")
        work_id = citation.get("work_id")
        if not isinstance(work_id, str) or work_id not in paper_index:
            _add_error(errors, "citation_work_missing", path + ".work_id", "citation points to a Work absent from package.papers")
        citation_evidence_ids = set(_string_ids(citation, "evidence_ids", errors, path))
        for evidence_id in citation_evidence_ids:
            if evidence_id not in evidence_index:
                _add_error(
                    errors,
                    "citation_evidence_missing",
                    path + ".evidence_ids",
                    "citation %s points to missing evidence %s" % (citekey, evidence_id),
                )
        for claim_id in _string_ids(citation, "claim_ids", errors, path):
            claim = claim_index.get(claim_id)
            if claim is None:
                _add_error(
                    errors,
                    "citation_claim_missing",
                    path + ".claim_ids",
                    "citation %s points to missing claim %s" % (citekey, claim_id),
                )
                continue
            if claim.get("work_id") != work_id:
                _add_error(
                    errors,
                    "citation_claim_work_mismatch",
                    path + ".claim_ids",
                    "citation %s names Work %s but claim %s belongs to another Work" % (citekey, work_id, claim_id),
                )
            missing_links = set(claim.get("evidence_ids") or []) - citation_evidence_ids
            if missing_links:
                _add_error(
                    errors,
                    "citation_evidence_underlinked",
                    path + ".evidence_ids",
                    "citation %s does not link every evidence id of claim %s" % (citekey, claim_id),
                )
        csl = citation.get("csl")
        if isinstance(csl, dict) and isinstance(citekey, str) and csl.get("id") != citekey:
            _add_error(errors, "citation_csl_id_mismatch", path + ".csl.id", "csl.id must equal the citekey")

    for position, paper in enumerate(papers):
        if not isinstance(paper, dict):
            continue
        path = "package.papers[%d]" % position
        work_id = paper.get("work_id")
        for claim_id in _string_ids(paper, "claim_ids", errors, path):
            claim = claim_index.get(claim_id)
            if claim is None:
                _add_error(errors, "paper_claim_missing", path + ".claim_ids", "paper lists missing claim %s" % claim_id)
            elif claim.get("work_id") != work_id:
                _add_error(errors, "paper_claim_work_mismatch", path + ".claim_ids", "paper and claim %s name different Works" % claim_id)
        for evidence_id in _string_ids(paper, "evidence_ids", errors, path):
            evidence_item = evidence_index.get(evidence_id)
            if evidence_item is None:
                _add_error(errors, "paper_evidence_missing", path + ".evidence_ids", "paper lists missing evidence %s" % evidence_id)
            elif evidence_item.get("work_id") != work_id:
                _add_error(errors, "paper_evidence_work_mismatch", path + ".evidence_ids", "paper and evidence %s name different Works" % evidence_id)

    # A budget/provider stop may record an open question about a claim that was
    # extracted but never verified; that claim id is listed in pending_claims
    # (or in the matching execution event), not in package.claims.
    pending_claim_ids: set[str] = set()
    preview_execution = package.get("execution")
    if isinstance(preview_execution, dict):
        for pending in preview_execution.get("pending_claims") or []:
            if isinstance(pending, dict) and isinstance(pending.get("claim_id"), str):
                pending_claim_ids.add(pending["claim_id"])
        for event_key in ("budget_events", "provider_errors"):
            for event in preview_execution.get(event_key) or []:
                if isinstance(event, dict) and isinstance(event.get("claim_id"), str):
                    pending_claim_ids.add(event["claim_id"])

    for position, item in enumerate(open_questions):
        if not isinstance(item, dict):
            continue
        path = "package.open_questions[%d]" % position
        for claim_id in _string_ids(item, "claim_ids", errors, path):
            if claim_id not in claim_index and claim_id not in pending_claim_ids:
                _add_error(errors, "open_question_claim_missing", path + ".claim_ids", "open question lists missing claim %s" % claim_id)
        for evidence_id in _string_ids(item, "evidence_ids", errors, path):
            if evidence_id not in evidence_index:
                _add_error(errors, "open_question_evidence_missing", path + ".evidence_ids", "open question lists missing evidence %s" % evidence_id)
        for work_id in _string_ids(item, "work_ids", errors, path):
            if work_id not in paper_index:
                _add_error(errors, "open_question_work_missing", path + ".work_ids", "open question lists missing Work %s" % work_id)

    def _walk_references(value: object, path: str) -> None:
        if isinstance(value, dict):
            for key, child in value.items():
                child_path = path + "." + key
                if key == "claim_id" and isinstance(child, str):
                    if child not in claim_index:
                        _add_error(errors, "comparison_claim_missing", child_path, "comparison references missing claim %s" % child)
                elif key == "claim_ids" and isinstance(child, list):
                    for claim_id in child:
                        if isinstance(claim_id, str) and claim_id not in claim_index:
                            _add_error(errors, "comparison_claim_missing", child_path, "comparison references missing claim %s" % claim_id)
                elif key == "evidence_id" and isinstance(child, str):
                    if child not in evidence_index:
                        _add_error(errors, "comparison_evidence_missing", child_path, "comparison references missing evidence %s" % child)
                elif key == "evidence_ids" and isinstance(child, list):
                    for evidence_id in child:
                        if isinstance(evidence_id, str) and evidence_id not in evidence_index:
                            _add_error(errors, "comparison_evidence_missing", child_path, "comparison references missing evidence %s" % evidence_id)
                elif key == "work_id" and isinstance(child, str):
                    if child not in paper_index:
                        _add_error(errors, "comparison_work_missing", child_path, "comparison references missing Work %s" % child)
                else:
                    _walk_references(child, child_path)
        elif isinstance(value, list):
            for index, child in enumerate(value):
                _walk_references(child, "%s[%d]" % (path, index))

    if package.get("comparisons") is not None:
        _walk_references(package["comparisons"], "package.comparisons")

    execution = package.get("execution")
    if not isinstance(execution, dict):
        _add_error(errors, "execution_missing", "package.execution", "execution must be an object")
    else:
        stop_reason = execution.get("stop_reason")
        if stop_reason not in STOP_REASONS:
            _add_error(errors, "invalid_stop_reason", "package.execution.stop_reason", "unknown stop_reason %r" % (stop_reason,))

    if not isinstance(get_run_data, dict):
        _add_error(errors, "get_run_data_invalid", "get_run", "get_run data must be an object")
    else:
        run = get_run_data.get("run")
        if not isinstance(run, dict):
            _add_error(errors, "get_run_run_missing", "get_run.run", "get_run data has no run object")
        else:
            if run.get("run_id") != run_id:
                _add_error(errors, "get_run_run_mismatch", "get_run.run.run_id", "get_run returns a different run_id")
        returned_package = get_run_data.get("package")
        if returned_package is None:
            _add_error(errors, "get_run_package_missing", "get_run.package", "get_run data has no package")
        elif returned_package != package:
            _add_error(errors, "get_run_package_mismatch", "get_run.package", "get_run package differs from the research package")
        else:
            checked["get_run_round_trip"] = True
        artifacts = get_run_data.get("artifacts")
        if not isinstance(artifacts, list):
            _add_error(errors, "get_run_artifacts_missing", "get_run.artifacts", "get_run data has no artifacts list")
        else:
            has_package_artifact = False
            for position, artifact in enumerate(artifacts):
                path = "get_run.artifacts[%d]" % position
                if not isinstance(artifact, dict):
                    _add_error(errors, "artifact_invalid", path, "artifact must be an object")
                    continue
                if artifact.get("kind") == "evidence_package":
                    has_package_artifact = True
                    if artifact.get("content") != package:
                        _add_error(errors, "artifact_package_mismatch", path + ".content", "the evidence_package artifact differs from the package")
                computed = _canonical_sha256(artifact.get("content"))
                if computed != artifact.get("content_sha256"):
                    _add_error(errors, "artifact_hash_mismatch", path + ".content_sha256", "artifact content_sha256 does not match the canonical JSON content")
                else:
                    checked["artifact_hashes"] += 1
            if not has_package_artifact:
                _add_error(errors, "get_run_evidence_package_artifact_missing", "get_run.artifacts", "get_run has no evidence_package artifact")

    return {"ok": not errors, "errors": errors, "checked": checked}


def baseline_candidates(package: object) -> list[dict[str, Any]]:
    """Return evidence-linked candidate baselines without upgrading any claim.

    Structured `reported` claim fields named `baseline` are the primary
    source.  If no such field exists, explicit mentions of the word
    "baseline" in a claim or its evidence are surfaced as weaker, labelled
    leads.  Every candidate keeps the claim ids and evidence ids it came from.
    """
    if not isinstance(package, dict):
        return []
    claims = package.get("claims")
    if not isinstance(claims, list):
        return []
    evidence_items = package.get("evidence")
    evidence_by_id = {
        item.get("evidence_id"): item
        for item in (evidence_items if isinstance(evidence_items, list) else [])
        if isinstance(item, dict) and isinstance(item.get("evidence_id"), str)
    }
    grouped: dict[tuple[str, str, str], dict[str, Any]] = {}

    def _offer(
        work_id: object,
        name: str,
        source: str,
        claim: Mapping[str, Any],
        evidence_ids: Sequence[str],
        quote: str | None,
    ) -> None:
        clean_name = " ".join(name.split())
        if not clean_name:
            return
        claim_id = claim.get("claim_id")
        if not isinstance(claim_id, str) or not isinstance(work_id, str):
            return
        key = (work_id, clean_name.casefold(), source)
        candidate = grouped.get(key)
        if candidate is None:
            identifier = hashlib.sha256(
                (work_id + "\0" + clean_name.casefold()).encode("utf-8")
            ).hexdigest()[:12]
            candidate = {
                "candidate_id": "bc-" + identifier,
                "name": clean_name,
                "work_id": work_id,
                "source": source,
                "status": "candidate_only",
                "claim_ids": [],
                "evidence_ids": [],
                "assessments": [],
                "quote": quote,
                "note": (
                    "Candidate only: derived from an evidence package claim; it is not an "
                    "independently verified baseline and is not an experiment recommendation."
                ),
            }
            grouped[key] = candidate
        if claim_id not in candidate["claim_ids"]:
            candidate["claim_ids"].append(claim_id)
        for evidence_id in evidence_ids:
            if isinstance(evidence_id, str) and evidence_id in evidence_by_id and evidence_id not in candidate["evidence_ids"]:
                candidate["evidence_ids"].append(evidence_id)
        assessment = claim.get("assessment")
        if isinstance(assessment, str) and assessment not in candidate["assessments"]:
            candidate["assessments"].append(assessment)
        if candidate["quote"] is None and quote:
            candidate["quote"] = quote

    for claim in claims:
        if not isinstance(claim, dict):
            continue
        work_id = claim.get("work_id")
        claim_evidence_ids = [
            item for item in (claim.get("evidence_ids") or []) if isinstance(item, str)
        ]
        reported = False
        for field in claim.get("fields") or []:
            if not isinstance(field, dict):
                continue
            if str(field.get("name", "")).strip().casefold() != "baseline":
                continue
            if field.get("status") != "reported":
                continue
            value = field.get("value")
            if isinstance(value, bool) or not isinstance(value, (str, int, float)):
                continue
            field_evidence_ids = [
                item for item in (field.get("evidence_ids") or []) if isinstance(item, str)
            ] or claim_evidence_ids
            _offer(work_id, str(value), "reported_baseline_field", claim, field_evidence_ids, None)
            reported = True
        if reported:
            continue
        # No structured baseline field for this claim: surface explicit
        # mentions of the word "baseline" as weaker, clearly labelled leads.
        sources = [(claim.get("proposition"), claim_evidence_ids)]
        for evidence_id in claim_evidence_ids:
            evidence_item = evidence_by_id.get(evidence_id)
            if isinstance(evidence_item, dict) and isinstance(evidence_item.get("text"), str):
                sources.append((evidence_item["text"], [evidence_id]))
        for text, source_evidence_ids in sources:
            if not isinstance(text, str):
                continue
            for sentence in _baseline_sentences(text):
                name = _baseline_mention_name(sentence)
                _offer(
                    work_id,
                    name,
                    "baseline_mention",
                    claim,
                    source_evidence_ids,
                    sentence,
                )
    return sorted(grouped.values(), key=lambda item: (item["name"].casefold(), item["candidate_id"]))


_BASELINE_ARTICLE = re.compile(
    r"\b(?:the|a|an)\s+([A-Za-z0-9][A-Za-z0-9_.+/-]*(?:\s+[A-Za-z0-9][A-Za-z0-9_.+/-]*){0,3}\s+baselines?)\b",
    re.IGNORECASE,
)
_BASELINE_GENERIC = re.compile(
    r"\b([A-Za-z0-9][A-Za-z0-9_.+/-]*(?:\s+[A-Za-z0-9][A-Za-z0-9_.+/-]*){0,3}\s+baselines?)\b",
    re.IGNORECASE,
)
_BASELINE_LEADING = frozenset(
    "a an the and or with under using over against from for in on to of by at as "
    "this that these those its their our".split()
)


def _baseline_sentences(text: str) -> list[str]:
    sentences = [
        sentence.strip()
        for sentence in re.split(r"(?<=[.!?])\s+|\n+", text.strip())
        if sentence.strip()
    ]
    return [sentence for sentence in sentences if "baseline" in sentence.casefold()]


def _baseline_mention_name(sentence: str) -> str:
    match = _BASELINE_ARTICLE.search(sentence)
    if match is None:
        match = _BASELINE_GENERIC.search(sentence)
    if match is None:
        return "baseline"
    words = match.group(1).split()
    while words and words[0].casefold() in _BASELINE_LEADING:
        words.pop(0)
    return " ".join(words) or "baseline"


# --- Derived brief sections ----------------------------------------------


def related_work_candidates(package: object) -> list[dict[str, Any]]:
    """Return one linked candidate per Work in the evidence package."""
    if not isinstance(package, dict):
        return []
    papers = package.get("papers")
    claims = package.get("claims")
    citations = package.get("citations")
    claim_list = [item for item in (claims if isinstance(claims, list) else []) if isinstance(item, dict)]
    citation_list = [
        item for item in (citations if isinstance(citations, list) else []) if isinstance(item, dict)
    ]
    candidates: list[dict[str, Any]] = []
    for paper in papers if isinstance(papers, list) else []:
        if not isinstance(paper, dict):
            continue
        work_id = paper.get("work_id")
        if not isinstance(work_id, str) or not work_id:
            continue
        claim_ids = [item for item in (paper.get("claim_ids") or []) if isinstance(item, str)]
        evidence_ids = [item for item in (paper.get("evidence_ids") or []) if isinstance(item, str)]
        counts: dict[str, int] = {}
        for claim in claim_list:
            if claim.get("claim_id") in claim_ids:
                assessment = claim.get("assessment")
                if isinstance(assessment, str):
                    counts[assessment] = counts.get(assessment, 0) + 1
        candidates.append(
            {
                "work_id": work_id,
                "title": paper.get("title"),
                "year": paper.get("year"),
                "origin": paper.get("origin"),
                "status": paper.get("status"),
                "rank": paper.get("rank"),
                "citation_keys": sorted(
                    {
                        item["citekey"]
                        for item in citation_list
                        if item.get("work_id") == work_id and isinstance(item.get("citekey"), str)
                    }
                ),
                "claim_ids": claim_ids,
                "evidence_ids": evidence_ids,
                "assessments": counts,
            }
        )
    return candidates


def _search_section(search_results: list[dict[str, Any]]) -> dict[str, Any]:
    queries: list[dict[str, Any]] = []
    works_by_id: dict[str, dict[str, Any]] = {}
    for entry in search_results or []:
        if not isinstance(entry, dict):
            continue
        query = entry.get("query")
        data = entry.get("data")
        data = data if isinstance(data, dict) else {}
        works = data.get("works")
        work_ids: list[str] = []
        for work in works if isinstance(works, list) else []:
            if not isinstance(work, dict):
                continue
            work_id = work.get("work_id")
            if isinstance(work_id, str) and work_id:
                work_ids.append(work_id)
                works_by_id.setdefault(work_id, work)
        queries.append(
            {
                "query": query,
                "total": data.get("total"),
                "work_ids": work_ids,
            }
        )
    return {
        "terms": [item["query"] for item in queries if isinstance(item.get("query"), str)],
        "queries": queries,
        "works": list(works_by_id.values()),
    }


def _comparison_summary(comparisons: object) -> dict[str, Any]:
    if not isinstance(comparisons, dict):
        return {"available": False}
    matrix = comparisons.get("matrix")
    rows = matrix.get("rows") if isinstance(matrix, dict) else None
    synthesis = comparisons.get("synthesis")

    def _count(key: str) -> int:
        value = comparisons.get(key)
        return len(value) if isinstance(value, list) else 0

    return {
        "available": True,
        "contract_version": comparisons.get("contract_version"),
        "synthesis_status": synthesis.get("status") if isinstance(synthesis, dict) else None,
        "matrix_row_count": len(rows) if isinstance(rows, list) else 0,
        "comparison_count": _count("comparisons"),
        "comparison_group_count": _count("comparison_groups"),
        "conflict_count": _count("conflicts"),
        "counter_evidence_count": _count("counter_evidence"),
        "insufficient_evidence_count": _count("insufficient_evidence"),
        "gap_count": _count("gaps"),
    }


def _status_message(stop_reason: object, stop_detail: object) -> str:
    if stop_reason == "completed":
        message = (
            "completed: at least one claim has a substantive verified assessment "
            "(supported, contradicted or mixed)."
        )
    elif stop_reason == "insufficient_evidence":
        message = (
            "insufficient evidence: no claim has a substantive verified assessment; "
            "open_questions and missing_sources list the missing sources or next steps."
        )
    elif stop_reason == "budget_exhausted":
        message = (
            "budget_exhausted: a recorded budget event stopped the run early; partial "
            "results are preserved and the brief is incomplete."
        )
    elif stop_reason == "provider_error":
        message = (
            "provider_error: a provider failure stopped the run early; see "
            "provider_errors and open_questions."
        )
    else:
        message = "unknown stop_reason: %r" % (stop_reason,)
    if isinstance(stop_detail, str) and stop_detail.strip():
        message += " Detail: " + stop_detail.strip()
    return message


def build_report(
    question: str,
    search_results: list[dict[str, Any]],
    package: dict[str, Any],
    get_run_data: object,
    *,
    warnings: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Assemble the evidence-linked Auto Research brief."""
    verification = verify_package(package, get_run_data, question=question)
    claims = package.get("claims") if isinstance(package.get("claims"), list) else []
    evidence = package.get("evidence") if isinstance(package.get("evidence"), list) else []
    citations = package.get("citations") if isinstance(package.get("citations"), list) else []
    open_questions = (
        package.get("open_questions") if isinstance(package.get("open_questions"), list) else []
    )
    execution = package.get("execution") if isinstance(package.get("execution"), dict) else {}
    stop_reason = execution.get("stop_reason")
    stop_detail = execution.get("stop_detail")
    assessments: dict[str, int] = {}
    claims_without_evidence: list[str] = []
    claims_without_substantive: list[str] = []
    for claim in claims:
        if not isinstance(claim, dict):
            continue
        assessment = claim.get("assessment")
        if isinstance(assessment, str):
            assessments[assessment] = assessments.get(assessment, 0) + 1
        claim_id = claim.get("claim_id")
        if isinstance(claim_id, str):
            if not claim.get("evidence_ids"):
                claims_without_evidence.append(claim_id)
            if assessment not in {"supported", "contradicted", "mixed"}:
                claims_without_substantive.append(claim_id)
    missing_sources = [
        {
            "open_question_id": item.get("open_question_id"),
            "code": item.get("code"),
            "message": item.get("detail") or item.get("question"),
        }
        for item in open_questions
        if isinstance(item, dict)
    ]
    status = {
        "stop_reason": stop_reason,
        "stop_detail": stop_detail,
        "message": _status_message(stop_reason, stop_detail),
        "evidence_sufficient": bool(claims) and len(claims_without_substantive) < len(claims),
        "run_complete": stop_reason == "completed",
        "budget_stopped": stop_reason == "budget_exhausted",
        "provider_error": stop_reason == "provider_error",
        "budget_events": execution.get("budget_events")
        if isinstance(execution.get("budget_events"), list)
        else [],
        "provider_errors": execution.get("provider_errors")
        if isinstance(execution.get("provider_errors"), list)
        else [],
        "pending_claim_count": len(execution.get("pending_claims") or [])
        if isinstance(execution.get("pending_claims"), list)
        else 0,
        "pending_claims": execution.get("pending_claims")
        if isinstance(execution.get("pending_claims"), list)
        else [],
        "missing_sources": missing_sources,
    }
    artifacts: list[dict[str, Any]] = []
    if isinstance(get_run_data, dict) and isinstance(get_run_data.get("artifacts"), list):
        for artifact in get_run_data["artifacts"]:
            if isinstance(artifact, dict):
                artifacts.append(
                    {
                        key: artifact.get(key)
                        for key in ("artifact_id", "ordinal", "kind", "content_sha256", "created_at")
                    }
                )
    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "report_kind": REPORT_KIND,
        "transport": "mcp-stdio",
        "question": package.get("question")
        if isinstance(package.get("question"), str)
        else question.strip(),
        "run_id": package.get("run_id"),
        "status": status,
        "search": _search_section(search_results),
        "claims": claims,
        "evidence": evidence,
        "citations": citations,
        "open_questions": open_questions,
        "related_work_candidates": related_work_candidates(package),
        "baseline_candidates": baseline_candidates(package),
        "coverage": {
            "claims": len(claims),
            "evidence": len(evidence),
            "citations": len(citations),
            "papers": len(package.get("papers") or [])
            if isinstance(package.get("papers"), list)
            else 0,
            "assessments": assessments,
            "claims_without_evidence": claims_without_evidence,
            "claims_without_substantive_assessment": claims_without_substantive,
            "open_question_codes": [
                item.get("code") for item in open_questions if isinstance(item, dict)
            ],
        },
        "comparison_summary": _comparison_summary(package.get("comparisons")),
        "budgets": execution.get("budgets"),
        "usage": execution.get("usage"),
        "verification": verification,
        "warnings": list(warnings or []),
        "artifacts": artifacts,
    }


# --- MCP stdio flow --------------------------------------------------------


class ClientError(Exception):
    """A structured failure of the client, transport or a server tool."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        tool: str | None = None,
        details: object = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.tool = tool
        self.details = details

    def to_dict(self) -> dict[str, Any]:
        value: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.tool is not None:
            value["tool"] = self.tool
        if self.details is not None:
            value["details"] = self.details
        return value


def derive_search_terms(question: str) -> list[str]:
    """Derive deterministic, de-duplicated search terms from a question."""
    terms: list[str] = []
    current: list[str] = []
    for character in question.casefold():
        if character.isalnum():
            current.append(character)
        elif current:
            terms.append("".join(current))
            current = []
    if current:
        terms.append("".join(current))
    unique: list[str] = []
    seen: set[str] = set()
    for term in terms:
        if len(term) < 2 or term in SEARCH_STOPWORDS or term in seen:
            continue
        seen.add(term)
        unique.append(term)
    return unique


def search_queries(question: str, explicit: Sequence[str] | None, maximum: int) -> list[str]:
    raw = list(explicit) if explicit else derive_search_terms(question)
    if not raw:
        raw = [question.strip()]
    queries: list[str] = []
    seen: set[str] = set()
    for value in raw:
        clean = " ".join(value.split())
        if not clean or clean.casefold() in seen:
            continue
        seen.add(clean.casefold())
        queries.append(clean)
        if len(queries) >= maximum:
            break
    return queries


def _server_invocation(args: argparse.Namespace) -> tuple[str, list[str]]:
    command = args.server_command or sys.executable
    if args.server_arg:
        return command, list(args.server_arg)
    return command, ["-m", "arle", "--db", args.db, "serve-mcp"]


def _envelope_warnings(tool: str, envelope: Mapping[str, Any]) -> list[dict[str, Any]]:
    collected: list[dict[str, Any]] = []
    for warning in envelope.get("warnings") or []:
        if isinstance(warning, dict):
            collected.append({"tool": tool, **warning})
    return collected


async def _call_tool(session: Any, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    result = await session.call_tool(name, arguments)
    envelope = getattr(result, "structuredContent", None)
    if not isinstance(envelope, dict):
        envelope = None
        for block in getattr(result, "content", None) or []:
            text = getattr(block, "text", None)
            if not isinstance(text, str):
                continue
            try:
                candidate = json.loads(text)
            except (TypeError, ValueError):
                continue
            if isinstance(candidate, dict):
                envelope = candidate
                break
    if not isinstance(envelope, dict):
        raise ClientError(
            "malformed_tool_response",
            "tool %s did not return a structured T06 envelope" % name,
            tool=name,
        )
    errors = envelope.get("errors")
    if getattr(result, "isError", False) or errors:
        details = errors if isinstance(errors, list) else []
        first = details[0] if details and isinstance(details[0], dict) else {}
        raise ClientError(
            str(first.get("code") or "tool_error"),
            str(first.get("message") or "tool %s returned an error envelope" % name),
            tool=name,
            details=details,
        )
    if envelope.get("schema_version") != "1.0":
        raise ClientError(
            "unsupported_envelope_schema",
            "tool %s returned an unsupported T06 envelope schema_version" % name,
            tool=name,
        )
    return envelope


def _research_arguments(args: argparse.Namespace) -> dict[str, Any]:
    arguments: dict[str, Any] = {"question": args.question}
    for field in (
        "max_papers",
        "max_calls",
        "max_tokens",
        "max_seconds",
        "k",
        "call_timeout",
    ):
        value = getattr(args, field, None)
        if value is not None:
            arguments[field] = value
    return arguments


async def _run_flow(args: argparse.Namespace) -> dict[str, Any]:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    command, server_args = _server_invocation(args)
    parameters = StdioServerParameters(
        command=command,
        args=server_args,
        env=dict(os.environ),
    )
    queries = search_queries(args.question, args.search_query, args.max_search_queries)
    search_results: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    async with stdio_client(parameters) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            listed = await session.list_tools()
            available = {getattr(tool, "name", None) for tool in listed.tools}
            missing = [name for name in REQUIRED_TOOLS if name not in available]
            if missing:
                raise ClientError(
                    "missing_required_tools",
                    "the MCP server does not expose: " + ", ".join(missing),
                )
            for query in queries:
                envelope = await _call_tool(
                    session,
                    "search_papers",
                    {"query": query, "limit": args.search_limit},
                )
                warnings.extend(_envelope_warnings("search_papers", envelope))
                data = envelope.get("data")
                if not isinstance(data, dict):
                    raise ClientError(
                        "malformed_tool_response",
                        "search_papers returned no data object",
                        tool="search_papers",
                    )
                search_results.append({"query": query, "data": data})
            research_envelope = await _call_tool(
                session, "research", _research_arguments(args)
            )
            warnings.extend(_envelope_warnings("research", research_envelope))
            package = research_envelope.get("data")
            if not isinstance(package, dict):
                raise ClientError(
                    "malformed_tool_response",
                    "research returned no evidence package object",
                    tool="research",
                )
            run_id = package.get("run_id")
            if not isinstance(run_id, str) or not run_id:
                raise ClientError(
                    "invalid_package",
                    "research evidence package has no run_id",
                    tool="research",
                )
            get_run_envelope = await _call_tool(session, "get_run", {"run_id": run_id})
            warnings.extend(_envelope_warnings("get_run", get_run_envelope))
            get_run_data = get_run_envelope.get("data")
            if not isinstance(get_run_data, dict):
                raise ClientError(
                    "malformed_tool_response",
                    "get_run returned no data object",
                    tool="get_run",
                )
    return {
        "search_results": search_results,
        "package": package,
        "get_run_data": get_run_data,
        "warnings": warnings,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="auto_research_client.py",
        description=(
            "Consume an ARLE evidence package through the official MCP SDK stdio "
            "client and print a machine-readable Auto Research brief."
        ),
        epilog=(
            "The flow is search_papers -> research -> get_run. Exit codes: 0 brief "
            "written (also when the evidence is insufficient or a budget stopped the "
            "run), 1 package backlink verification failed, 2 MCP transport or tool "
            "error (a JSON error object is written to stderr)."
        ),
    )
    parser.add_argument("--question", required=True, help="Research question.")
    parser.add_argument(
        "--db",
        metavar="PATH",
        help=(
            "SQLite database passed to the default server command; the client never "
            "opens it. Required unless --server-arg supplies a custom server command."
        ),
    )
    parser.add_argument(
        "--search-query",
        action="append",
        metavar="QUERY",
        help="Explicit search_papers query (repeatable); defaults to question terms.",
    )
    parser.add_argument("--search-limit", type=int, default=20, help="search_papers limit (default 20).")
    parser.add_argument(
        "--max-search-queries",
        type=int,
        default=8,
        help="Cap on the number of search_papers calls (default 8).",
    )
    parser.add_argument("--max-papers", type=int, default=None, help="Pass through to research.")
    parser.add_argument("--max-calls", type=int, default=None, help="Pass through to research.")
    parser.add_argument("--max-tokens", type=int, default=None, help="Pass through to research.")
    parser.add_argument("--max-seconds", type=float, default=None, help="Pass through to research.")
    parser.add_argument("--k", type=int, default=None, help="Pass through to research.")
    parser.add_argument("--call-timeout", type=float, default=None, help="Pass through to research.")
    parser.add_argument("--out", metavar="PATH", help="Write the brief JSON here instead of stdout.")
    parser.add_argument(
        "--package-out", metavar="PATH", help="Also write the raw research evidence package here."
    )
    parser.add_argument(
        "--summary", action="store_true", help="Print a short human summary to stderr."
    )
    parser.add_argument(
        "--server-command", default=None, help="Server executable (default: this Python interpreter)."
    )
    parser.add_argument(
        "--server-arg",
        action="append",
        default=None,
        metavar="ARG",
        help=(
            "Argument for a custom server command (repeatable; use --server-arg=--flag). "
            "When given these replace the default '-m arle --db PATH serve-mcp' arguments."
        ),
    )
    return parser


def _write_json(path: str, value: object) -> None:
    Path(path).write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def _emit_error(error: ClientError) -> None:
    payload = {
        "schema_version": REPORT_SCHEMA_VERSION,
        "report_kind": "arle-auto-research-client-error-v1",
        "errors": [error.to_dict()],
    }
    sys.stderr.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stderr.flush()


def _emit_summary(report: Mapping[str, Any]) -> None:
    status = report.get("status") or {}
    coverage = report.get("coverage") or {}
    lines = [
        "question: %s" % report.get("question"),
        "run_id: %s" % report.get("run_id"),
        "stop_reason: %s" % status.get("stop_reason"),
        "evidence_sufficient: %s" % status.get("evidence_sufficient"),
        "claims: %s evidence: %s citations: %s"
        % (coverage.get("claims"), coverage.get("evidence"), coverage.get("citations")),
        "baseline_candidates: %s related_work_candidates: %s"
        % (len(report.get("baseline_candidates") or []), len(report.get("related_work_candidates") or [])),
        "verification_ok: %s" % (report.get("verification") or {}).get("ok"),
        "message: %s" % status.get("message"),
    ]
    sys.stderr.write("\n".join(lines) + "\n")
    sys.stderr.flush()


def _find_client_error(error: BaseException) -> ClientError | None:
    """Unwrap a ClientError raised inside an anyio/ExceptionGroup task group."""
    if isinstance(error, ClientError):
        return error
    if isinstance(error, BaseExceptionGroup):
        for child in error.exceptions:
            found = _find_client_error(child)
            if found is not None:
                return found
    return None


def _run_async(coro: Any) -> Any:
    if sys.platform == "win32":
        policy_class = getattr(asyncio, "WindowsSelectorEventLoopPolicy", None)
        if policy_class is not None:
            # The selector loop makes the SDK's Windows fallback (subprocess.Popen
            # wrapped as an async stream) available in restricted tokens where
            # asyncio's overlapped pipe creation is denied.
            asyncio.set_event_loop_policy(policy_class())
    return asyncio.run(coro)


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    if not args.db and not args.server_arg:
        parser.error("--db is required unless --server-arg supplies a custom server command")
    if args.max_search_queries < 1:
        parser.error("--max-search-queries must be >= 1")
    try:
        collected = _run_async(_run_flow(args))
    except Exception as error:  # transport, pipe, server-process or tool failure
        client_error = _find_client_error(error)
        if client_error is None:
            client_error = ClientError("transport_error", "%s: %s" % (type(error).__name__, error))
        _emit_error(client_error)
        return 2
    report = build_report(
        args.question,
        collected["search_results"],
        collected["package"],
        collected["get_run_data"],
        warnings=collected["warnings"],
    )
    if args.package_out:
        _write_json(args.package_out, collected["package"])
    if args.out:
        _write_json(args.out, report)
    else:
        sys.stdout.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        sys.stdout.flush()
    if args.summary:
        _emit_summary(report)
    return 0 if report["verification"]["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "REPORT_KIND",
    "REPORT_SCHEMA_VERSION",
    "REQUIRED_TOOLS",
    "STOP_REASONS",
    "baseline_candidates",
    "build_report",
    "derive_search_terms",
    "main",
    "related_work_candidates",
    "search_queries",
    "verify_package",
]
