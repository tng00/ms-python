"""Models for the streaming similarity baseline and corpus evaluation."""

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from school_lab.models import Evidence

Method = Literal["token", "ast"]
Split = Literal["tuning", "evaluation"]
DerivationRelation = Literal[
    "exact_copy",
    "formatting_change",
    "identifier_rename",
    "common_template",
    "independent",
]
PairStatus = Literal["ok", "insufficient_data", "syntax_error", "tokenize_error"]
FeatureErrorCode = Literal["syntax_error", "tokenize_error"]
NGram = tuple[str, ...]
LineSpan = tuple[int, int]

POSITIVE_RELATIONS: frozenset[str] = frozenset(
    {"exact_copy", "formatting_change", "identifier_rename"}
)
DERIVATION_RELATIONS: frozenset[str] = frozenset(
    {
        "exact_copy",
        "formatting_change",
        "identifier_rename",
        "common_template",
        "independent",
    }
)
SPLITS: frozenset[str] = frozenset({"tuning", "evaluation"})


@dataclass(frozen=True, slots=True)
class CorpusSubmission:
    submission_id: str
    student_id: str
    assignment_id: str
    family_id: str
    split: Split
    variant: str
    derived_from: str | None
    provenance: str
    code: str


@dataclass(frozen=True, slots=True)
class CorpusPair:
    pair_id: str
    left_submission_id: str
    right_submission_id: str
    assignment_id: str
    family_id: str | None
    left_family_id: str
    right_family_id: str
    split: Split
    derivation_relation: DerivationRelation
    template_only: bool
    provenance: str


@dataclass(frozen=True, slots=True)
class CodeFeatures:
    submission_id: str
    student_id: str
    assignment_id: str
    method: Method
    ngram_size: int
    ngrams: frozenset[NGram]
    locations: Mapping[NGram, LineSpan]
    template_ngrams: frozenset[NGram]
    template_lines: tuple[int, ...]
    template_line_count: int
    error: str | None = None
    error_code: FeatureErrorCode | None = None


@dataclass(frozen=True, slots=True)
class TemplateInfo:
    template_line_count: int
    left_template_lines: tuple[int, ...]
    right_template_lines: tuple[int, ...]
    shared_ngram_count: int
    shared_template_ngram_count: int
    template_explained: bool


@dataclass(frozen=True, slots=True)
class SimilarityPair:
    left_submission_id: str
    right_submission_id: str
    assignment_id: str
    method: Method
    score: float | None
    status: PairStatus
    evidence: tuple[Evidence, ...]
    template: TemplateInfo
    explanation: str
    review_required: bool


@dataclass(frozen=True, slots=True)
class RevisionGroup:
    assignment_id: str
    student_id: str
    submission_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SimilarityConfig:
    method: Method = "token"
    ngram_size: int = 3
    top_k: int = 10
    review_threshold: float = 0.5
    max_evidence: int = 20
    config_version: str = "lab2-v1"
    analyzer_version: str = "2.0.0"

    def __post_init__(self) -> None:
        if self.method not in {"token", "ast"}:
            raise ValueError(f"Unknown similarity method: {self.method!r}")
        if self.ngram_size < 1:
            raise ValueError("ngram_size must be at least 1")
        if self.top_k < 1:
            raise ValueError("top_k must be at least 1")
        if not math.isfinite(self.review_threshold) or not 0.0 <= self.review_threshold <= 1.0:
            raise ValueError("review_threshold must be a finite number in [0, 1]")
        if self.max_evidence < 1:
            raise ValueError("max_evidence must be at least 1")
        if not self.config_version.strip():
            raise ValueError("config_version must be non-empty")
        if not self.analyzer_version.strip():
            raise ValueError("analyzer_version must be non-empty")


@dataclass(frozen=True, slots=True)
class SimilarityReport:
    report_id: str
    method: Method
    analyzer_version: str
    config_version: str
    config_hash: str
    review_threshold: float
    submissions_processed: int
    candidate_pairs_evaluated: int
    skipped_same_student_pairs: int
    revisions: tuple[RevisionGroup, ...]
    pairs: tuple[SimilarityPair, ...]
    created_at: str
