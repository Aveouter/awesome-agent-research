"""Pure, standard-library metric functions for the ARLE benchmark runner.

Undefined metrics are represented by ``None``.  A retrieval metric is undefined
when there is no relevant gold document for the case (the denominator is zero);
it is never reported as a zero score.
"""
from __future__ import annotations

import math
import random
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any


def _relevant_set(relevant_ids: Iterable[str]) -> set[str]:
    return set(relevant_ids)


def recall_at_k(ranked_ids: Sequence[str], relevant_ids: Iterable[str], k: int) -> float | None:
    """Share of relevant gold ids found in the first ``k`` ranked ids."""
    relevant = _relevant_set(relevant_ids)
    if not relevant:
        return None
    hit_ids = set(ranked_ids[:k]) & relevant
    return len(hit_ids) / len(relevant)


def mrr(ranked_ids: Sequence[str], relevant_ids: Iterable[str]) -> float | None:
    """Reciprocal rank of the first relevant ranked id (0.0 when absent)."""
    relevant = _relevant_set(relevant_ids)
    if not relevant:
        return None
    for rank, item_id in enumerate(ranked_ids, start=1):
        if item_id in relevant:
            return 1.0 / rank
    return 0.0


def ndcg_at_k(ranked_ids: Sequence[str], relevant_ids: Iterable[str], k: int) -> float | None:
    """Binary-relevance nDCG@k with the standard log2 discount."""
    relevant = _relevant_set(relevant_ids)
    if not relevant:
        return None
    dcg = sum(
        1.0 / math.log2(rank + 1)
        for rank, item_id in enumerate(ranked_ids[:k], start=1)
        if item_id in relevant
    )
    ideal_hits = min(k, len(relevant))
    idcg = sum(1.0 / math.log2(rank + 1) for rank in range(1, ideal_hits + 1))
    return dcg / idcg


def normalize_answer(text: str) -> str:
    """Case-fold, NFKC-normalise, drop Unicode punctuation and collapse spaces."""
    folded = unicodedata.normalize("NFKC", text).casefold()
    without_punctuation = "".join(
        ch for ch in folded if not unicodedata.category(ch).startswith("P")
    )
    return " ".join(without_punctuation.split())


def exact_match(answer: str | None, acceptable_answers: Sequence[str]) -> float | None:
    """1.0 for a normalised match against any acceptable gold answer, else 0.0.

    Returns ``None`` when there is no gold answer (zero denominator).
    """
    if not acceptable_answers:
        return None
    if answer is None:
        return 0.0
    normalized = normalize_answer(answer)
    return 1.0 if any(normalized == normalize_answer(gold) for gold in acceptable_answers) else 0.0


def citation_counts(
    predicted_ids: Iterable[str], gold_ids: Iterable[str]
) -> tuple[int, int, int]:
    """Return ``(true_positive, predicted, gold)`` citation counts."""
    predicted = set(predicted_ids)
    gold = set(gold_ids)
    return len(predicted & gold), len(predicted), len(gold)


def citation_precision(
    predicted_ids: Iterable[str], gold_ids: Iterable[str]
) -> float | None:
    """Share of predicted citations that are in the gold set (NA if none made)."""
    true_positive, predicted, _ = citation_counts(predicted_ids, gold_ids)
    if predicted == 0:
        return None
    return true_positive / predicted


def citation_recall(
    predicted_ids: Iterable[str], gold_ids: Iterable[str]
) -> float | None:
    """Share of gold citations that were predicted (NA if gold is empty)."""
    true_positive, _, gold = citation_counts(predicted_ids, gold_ids)
    if gold == 0:
        return None
    return true_positive / gold


def citation_f1(
    predicted_ids: Iterable[str], gold_ids: Iterable[str]
) -> float | None:
    """``2TP / (predicted + gold)``; NA for empty gold, 0 when nothing was cited."""
    true_positive, predicted, gold = citation_counts(predicted_ids, gold_ids)
    if gold == 0:
        return None
    return 2 * true_positive / (predicted + gold)


@dataclass(frozen=True)
class CaseScore:
    """Per-case metric values plus aggregation weights (0 = not applicable)."""

    values: dict[str, float | None]
    weights: dict[str, float]


def metric_names(k_values: Sequence[int]) -> tuple[str, ...]:
    """Canonical metric ordering for a run with the given cut-off values."""
    names = [f"recall@{k}" for k in k_values]
    names.append("mrr")
    names.extend(f"ndcg@{k}" for k in k_values)
    names.extend((
        "exact_match",
        "citation_precision",
        "citation_recall",
        "citation_f1",
    ))
    return tuple(names)


def _ids(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str) or not isinstance(value, Sequence):
        raise TypeError("expected a sequence of string ids")
    if not all(isinstance(item, str) for item in value):
        raise TypeError("expected a sequence of string ids")
    return list(value)


def score_case(
    output: Mapping[str, Any] | None,
    gold: Mapping[str, Any] | None,
    k_values: Sequence[int],
) -> CaseScore:
    """Score one case from its normalised output and gold objects.

    Missing fields behave like an empty prediction: they earn no credit for a
    gold-bearing metric and the case still counts in that metric denominator.
    """
    output = output or {}
    gold = gold or {}
    ranked_ids = _ids(output.get("ranked_ids"))
    predicted_citations = _ids(output.get("citations"))
    answer = output.get("answer")
    relevant_ids = _ids(gold.get("relevant_ids"))
    answers = _ids(gold.get("answers"))
    gold_citations = _ids(gold.get("citation_ids"))

    values: dict[str, float | None] = {}
    weights: dict[str, float] = {}
    has_relevant = 1.0 if relevant_ids else 0.0
    for k in k_values:
        values[f"recall@{k}"] = recall_at_k(ranked_ids, relevant_ids, k)
        weights[f"recall@{k}"] = has_relevant
    values["mrr"] = mrr(ranked_ids, relevant_ids)
    weights["mrr"] = has_relevant
    for k in k_values:
        values[f"ndcg@{k}"] = ndcg_at_k(ranked_ids, relevant_ids, k)
        weights[f"ndcg@{k}"] = has_relevant
    values["exact_match"] = exact_match(answer, answers)
    weights["exact_match"] = 1.0 if answers else 0.0
    true_positive, predicted, gold_count = citation_counts(
        predicted_citations, gold_citations
    )
    values["citation_precision"] = citation_precision(
        predicted_citations, gold_citations
    )
    weights["citation_precision"] = float(predicted)
    values["citation_recall"] = citation_recall(predicted_citations, gold_citations)
    weights["citation_recall"] = float(gold_count)
    values["citation_f1"] = citation_f1(predicted_citations, gold_citations)
    weights["citation_f1"] = float(predicted + gold_count) if gold_count else 0.0
    return CaseScore(values=values, weights=weights)


def weighted_mean(
    values: Sequence[float | None], weights: Sequence[float]
) -> float | None:
    """Weighted mean returning ``None`` when the total weight is zero."""
    if len(values) != len(weights):
        raise ValueError("values and weights must have the same length")
    pairs = []
    for value, weight in zip(values, weights):
        if weight == 0:
            continue
        if value is None:
            raise ValueError("a positive weight requires a defined value")
        pairs.append((value, weight))
    total_weight = math.fsum(weight for _, weight in pairs)
    if total_weight == 0:
        return None
    total = math.fsum(value * weight for value, weight in pairs)
    return total / total_weight


def aggregate_scores(scores: Sequence[CaseScore]) -> dict[str, float | None]:
    """Weighted macro/micro aggregate for every metric name in ``scores``."""
    if not scores:
        raise ValueError("at least one case score is required")
    names = tuple(scores[0].values)
    aggregate: dict[str, float | None] = {}
    for name in names:
        aggregate[name] = weighted_mean(
            [score.values[name] for score in scores],
            [score.weights[name] for score in scores],
        )
    return aggregate


def make_resamples(case_count: int, samples: int, seed: int) -> list[tuple[int, ...]]:
    """Return seeded bootstrap index tuples; the same seed always gives the same plan."""
    if case_count <= 0:
        raise ValueError("case_count must be positive")
    if samples <= 0:
        raise ValueError("samples must be positive")
    rng = random.Random(seed)
    return [tuple(rng.randrange(case_count) for _ in range(case_count)) for _ in range(samples)]


def _percentile(ordered: Sequence[float], quantile: float) -> float:
    """Linear-interpolated percentile of a sorted sequence."""
    if len(ordered) == 1:
        return ordered[0]
    position = quantile * (len(ordered) - 1)
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    fraction = position - lower
    return ordered[lower] + (ordered[upper] - ordered[lower]) * fraction


def _interval(stats: Sequence[float], confidence: float) -> dict[str, float] | None:
    if not stats:
        return None
    if not 0 < confidence < 1:
        raise ValueError("confidence must be between 0 and 1")
    ordered = sorted(stats)
    alpha = (1 - confidence) / 2
    return {"low": _percentile(ordered, alpha), "high": _percentile(ordered, 1 - alpha)}


def bootstrap_ci(
    values: Sequence[float | None],
    weights: Sequence[float],
    resamples: Sequence[Sequence[int]],
    confidence: float = 0.95,
) -> dict[str, float] | None:
    """Percentile bootstrap CI over the weighted mean, skipping undefined samples."""
    stats: list[float] = []
    for sample in resamples:
        stat = weighted_mean(
            [values[index] for index in sample],
            [weights[index] for index in sample],
        )
        if stat is not None:
            stats.append(stat)
    return _interval(stats, confidence)


def paired_bootstrap_ci(
    a_values: Sequence[float | None],
    a_weights: Sequence[float],
    b_values: Sequence[float | None],
    b_weights: Sequence[float],
    resamples: Sequence[Sequence[int]],
    confidence: float = 0.95,
) -> tuple[float | None, dict[str, float] | None]:
    """Observed ``a - b`` delta and its seeded paired percentile bootstrap CI.

    Both systems are evaluated on the same resampled case indices; a sample is
    skipped for this metric when either system is undefined on it.
    """
    mean_a = weighted_mean(a_values, a_weights)
    mean_b = weighted_mean(b_values, b_weights)
    if mean_a is None or mean_b is None:
        return None, None
    stats: list[float] = []
    for sample in resamples:
        sample_a = weighted_mean(
            [a_values[index] for index in sample],
            [a_weights[index] for index in sample],
        )
        sample_b = weighted_mean(
            [b_values[index] for index in sample],
            [b_weights[index] for index in sample],
        )
        if sample_a is not None and sample_b is not None:
            stats.append(sample_a - sample_b)
    return mean_a - mean_b, _interval(stats, confidence)
