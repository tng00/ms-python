"""Feature index, top-k selection, revisions, and similarity report creation."""

import heapq
import math
import uuid
from collections.abc import Iterable, Iterator, Mapping
from datetime import UTC, datetime

from school_lab.hashing import sha256_hex
from school_lab.similarity.compare import compare_features, score_features
from school_lab.similarity.models import (
    CodeFeatures,
    Method,
    RevisionGroup,
    SimilarityConfig,
    SimilarityPair,
    SimilarityReport,
)

DEFAULT_THRESHOLDS: dict[Method, float] = {"token": 0.5, "ast": 0.5}


def similarity_config_payload(
    config: SimilarityConfig,
    templates: Mapping[str, str],
) -> dict[str, object]:
    return {
        "analyzer_version": config.analyzer_version,
        "config_version": config.config_version,
        "max_evidence": config.max_evidence,
        "method": config.method,
        "ngram_size": config.ngram_size,
        "review_threshold": config.review_threshold,
        "templates": {key: templates[key] for key in sorted(templates)},
        "top_k": config.top_k,
    }


class SimilarityIndex:
    """In-memory index of feature sets with all eligible same-assignment pairs."""

    def __init__(self) -> None:
        self._features: list[CodeFeatures] = []
        self._by_id: dict[str, CodeFeatures] = {}
        self._by_assignment: dict[str, list[int]] = {}

    def add(self, features: CodeFeatures) -> None:
        if features.submission_id in self._by_id:
            raise ValueError(f"Submission {features.submission_id!r} is already indexed")
        index = len(self._features)
        self._features.append(features)
        self._by_id[features.submission_id] = features
        self._by_assignment.setdefault(features.assignment_id, []).append(index)

    def get(self, submission_id: str) -> CodeFeatures | None:
        return self._by_id.get(submission_id)

    def all(self) -> tuple[CodeFeatures, ...]:
        return tuple(self._features)

    def __len__(self) -> int:
        return len(self._features)

    def candidate_pairs(self) -> set[tuple[int, int]]:
        """Enumerate same-assignment pairs of different students, including zero-overlap pairs."""
        candidates: set[tuple[int, int]] = set()
        for indices in self._by_assignment.values():
            for position, left_index in enumerate(indices):
                left = self._features[left_index]
                for right_index in indices[position + 1 :]:
                    right = self._features[right_index]
                    if left.student_id == right.student_id:
                        continue
                    candidates.add((left_index, right_index))
        return candidates


def _revisions(index: SimilarityIndex) -> tuple[tuple[RevisionGroup, ...], int]:
    groups: dict[tuple[str, str], list[str]] = {}
    for features in index.all():
        key = (features.assignment_id, features.student_id)
        groups.setdefault(key, []).append(features.submission_id)
    revisions: list[RevisionGroup] = []
    skipped_pairs = 0
    for (assignment_id, student_id), submission_ids in sorted(groups.items()):
        if len(submission_ids) > 1:
            revisions.append(
                RevisionGroup(
                    assignment_id=assignment_id,
                    student_id=student_id,
                    submission_ids=tuple(sorted(submission_ids)),
                )
            )
            skipped_pairs += len(submission_ids) * (len(submission_ids) - 1) // 2
    return tuple(revisions), skipped_pairs


def _score_sort_value(score: float | None) -> float:
    return math.inf if score is None else -score


def _pair_sort_key(pair: SimilarityPair) -> tuple[float, str, str, str]:
    return (
        _score_sort_value(pair.score),
        pair.left_submission_id,
        pair.right_submission_id,
        pair.method,
    )


def _candidate_rank_key(
    left: CodeFeatures,
    right: CodeFeatures,
) -> tuple[float, str, str, str]:
    score, _ = score_features(left, right)
    if left.submission_id <= right.submission_id:
        left_id, right_id = left.submission_id, right.submission_id
    else:
        left_id, right_id = right.submission_id, left.submission_id
    return (_score_sort_value(score), left_id, right_id, left.method)


def _ranked_candidates(
    candidates: Iterable[tuple[int, int]],
    features: tuple[CodeFeatures, ...],
) -> Iterator[tuple[tuple[float, str, str, str], int, int]]:
    for left_index, right_index in candidates:
        left = features[left_index]
        right = features[right_index]
        yield _candidate_rank_key(left, right), left_index, right_index


def _ordered_pair(
    left: CodeFeatures,
    right: CodeFeatures,
    *,
    config: SimilarityConfig,
) -> SimilarityPair:
    if left.submission_id <= right.submission_id:
        first, second = left, right
    else:
        first, second = right, left
    return compare_features(
        first,
        second,
        threshold=config.review_threshold,
        max_evidence=config.max_evidence,
    )


def analyze_index(
    index: SimilarityIndex,
    config: SimilarityConfig,
    templates: Mapping[str, str],
) -> SimilarityReport:
    candidates = index.candidate_pairs()
    all_features = index.all()
    # Two-phase top-k: rank all candidates with lightweight scores first, then
    # build evidence/explanation only for selected pairs.
    selected = heapq.nsmallest(
        config.top_k,
        _ranked_candidates(candidates, all_features),
        key=lambda item: item[0],
    )
    selected.sort(key=lambda item: item[0])
    pairs = [
        _ordered_pair(
            all_features[left_index],
            all_features[right_index],
            config=config,
        )
        for _, left_index, right_index in selected
    ]
    pairs.sort(key=_pair_sort_key)
    revisions, skipped_pairs = _revisions(index)
    payload = similarity_config_payload(config, templates)
    return SimilarityReport(
        report_id=str(uuid.uuid4()),
        method=config.method,
        analyzer_version=config.analyzer_version,
        config_version=config.config_version,
        config_hash=sha256_hex(payload),
        review_threshold=config.review_threshold,
        submissions_processed=len(index),
        candidate_pairs_evaluated=len(candidates),
        skipped_same_student_pairs=skipped_pairs,
        revisions=revisions,
        pairs=tuple(pairs[: config.top_k]),
        created_at=datetime.now(UTC).isoformat(),
    )
