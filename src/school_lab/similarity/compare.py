"""Pairwise comparison: token/AST Jaccard scores, evidence, and template attribution."""

import math

from school_lab.models import Evidence
from school_lab.similarity.models import (
    CodeFeatures,
    NGram,
    PairStatus,
    SimilarityPair,
    TemplateInfo,
)


def jaccard(left: frozenset[NGram], right: frozenset[NGram]) -> float | None:
    union = left | right
    if not union:
        return None
    return len(left & right) / len(union)


def _method_label(features: CodeFeatures) -> str:
    if features.method == "token":
        return f"Token {features.ngram_size}-gram"
    return f"Normalized AST {features.ngram_size}-gram"


def _build_evidence(
    left: CodeFeatures,
    right: CodeFeatures,
    shared: frozenset[NGram],
    max_evidence: int,
) -> tuple[Evidence, ...]:
    evidence: list[Evidence] = []
    seen: set[Evidence] = set()
    ordered = sorted(
        shared,
        key=lambda ngram: (left.locations[ngram], right.locations[ngram], ngram),
    )
    for ngram in ordered[:max_evidence]:
        for features in (left, right):
            start_line, end_line = features.locations[ngram]
            item = Evidence(
                submission_id=features.submission_id,
                field="code",
                start_line=start_line,
                end_line=end_line,
            )
            if item not in seen:
                seen.add(item)
                evidence.append(item)
    return tuple(evidence)


def _template_info(
    left: CodeFeatures,
    right: CodeFeatures,
    shared: frozenset[NGram],
    shared_template: frozenset[NGram],
) -> TemplateInfo:
    template_explained = bool(shared) and len(shared) == len(shared_template)
    return TemplateInfo(
        template_line_count=left.template_line_count,
        left_template_lines=left.template_lines,
        right_template_lines=right.template_lines,
        shared_ngram_count=len(shared),
        shared_template_ngram_count=len(shared_template),
        template_explained=template_explained,
    )


def _error_status(left: CodeFeatures, right: CodeFeatures) -> PairStatus:
    error_codes = {left.error_code, right.error_code}
    if "syntax_error" in error_codes:
        return "syntax_error"
    return "tokenize_error"


def _validate_pair_features(left: CodeFeatures, right: CodeFeatures) -> None:
    if left.submission_id == right.submission_id:
        raise ValueError("Cannot compare a submission with itself")
    if left.method != right.method:
        raise ValueError("Cannot compare features produced by different methods")
    if left.assignment_id != right.assignment_id:
        raise ValueError("Cannot compare submissions from different assignments")
    if left.student_id == right.student_id:
        raise ValueError("Cannot compare submissions by the same student; track revisions instead")


def score_features(
    left: CodeFeatures,
    right: CodeFeatures,
) -> tuple[float | None, PairStatus]:
    """Compute only Jaccard score/status for candidate ranking.

    Full evidence, explanation and template details are intentionally deferred
    to compare_features so top-k ranking does not build discarded payloads.
    """
    _validate_pair_features(left, right)
    if left.error is not None or right.error is not None:
        return None, _error_status(left, right)
    shared = left.ngrams & right.ngrams
    union = left.ngrams | right.ngrams
    if not union:
        return None, "insufficient_data"
    return len(shared) / len(union), "ok"


def compare_features(
    left: CodeFeatures,
    right: CodeFeatures,
    *,
    threshold: float,
    max_evidence: int = 20,
) -> SimilarityPair:
    _validate_pair_features(left, right)
    if not math.isfinite(threshold) or not 0.0 <= threshold <= 1.0:
        raise ValueError("threshold must be a finite number in [0, 1]")
    if max_evidence < 1:
        raise ValueError("max_evidence must be at least 1")

    shared = left.ngrams & right.ngrams
    union = left.ngrams | right.ngrams
    shared_template = shared & left.template_ngrams & right.template_ngrams
    template = _template_info(left, right, shared, shared_template)
    label = _method_label(left)

    if left.error is not None or right.error is not None:
        error_parts = [
            f"{features.submission_id}: {features.error}"
            for features in (left, right)
            if features.error is not None
        ]
        return SimilarityPair(
            left_submission_id=left.submission_id,
            right_submission_id=right.submission_id,
            assignment_id=left.assignment_id,
            method=left.method,
            score=None,
            status=_error_status(left, right),
            evidence=(),
            template=template,
            explanation=f"Cannot compare {label}: {'; '.join(error_parts)} (score=null).",
            review_required=False,
        )

    if not union:
        return SimilarityPair(
            left_submission_id=left.submission_id,
            right_submission_id=right.submission_id,
            assignment_id=left.assignment_id,
            method=left.method,
            score=None,
            status="insufficient_data",
            evidence=(),
            template=template,
            explanation=(
                f"{label} Jaccard is undefined: the feature union is empty "
                "(insufficient data, score=null)."
            ),
            review_required=False,
        )

    score = len(shared) / len(union)
    explanation = f"{label} Jaccard={score:.3f} ({len(shared)} shared / {len(union)} union)."
    if template.template_explained:
        explanation += (
            " All shared features are confined to allowed template lines; "
            "template overlap alone is not evidence of derivation."
        )
    elif template.shared_template_ngram_count:
        explanation += (
            f" {template.shared_template_ngram_count} of {template.shared_ngram_count} "
            "shared features are template-only; the rest is outside the allowed template."
        )
    elif template.left_template_lines or template.right_template_lines:
        explanation += " Template lines were detected, but they do not explain the shared features."

    review_required = score >= threshold and not template.template_explained
    evidence = _build_evidence(left, right, shared, max_evidence)
    return SimilarityPair(
        left_submission_id=left.submission_id,
        right_submission_id=right.submission_id,
        assignment_id=left.assignment_id,
        method=left.method,
        score=score,
        status="ok",
        evidence=evidence,
        template=template,
        explanation=explanation,
        review_required=review_required,
    )
