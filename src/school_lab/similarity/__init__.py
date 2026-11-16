"""Streaming similarity baseline, AST comparison, and corpus evaluation."""

from school_lab.similarity.ast_features import extract_ast_features
from school_lab.similarity.compare import compare_features, jaccard, score_features
from school_lab.similarity.corpus import (
    CorpusLineError,
    parse_corpus_pair,
    parse_corpus_submission,
    stream_corpus_pairs,
)
from school_lab.similarity.features import extract_features
from school_lab.similarity.models import (
    DERIVATION_RELATIONS,
    POSITIVE_RELATIONS,
    CodeFeatures,
    CorpusPair,
    CorpusSubmission,
    RevisionGroup,
    SimilarityConfig,
    SimilarityPair,
    SimilarityReport,
    TemplateInfo,
)
from school_lab.similarity.pipeline import (
    iter_corpus_features,
    iter_corpus_submissions,
    stream_corpus_features,
)
from school_lab.similarity.service import (
    DEFAULT_THRESHOLDS,
    SimilarityIndex,
    analyze_index,
    similarity_config_payload,
)
from school_lab.similarity.token_features import extract_token_features

__all__ = [
    "DEFAULT_THRESHOLDS",
    "DERIVATION_RELATIONS",
    "POSITIVE_RELATIONS",
    "CodeFeatures",
    "CorpusLineError",
    "CorpusPair",
    "CorpusSubmission",
    "RevisionGroup",
    "SimilarityConfig",
    "SimilarityIndex",
    "SimilarityPair",
    "SimilarityReport",
    "TemplateInfo",
    "analyze_index",
    "compare_features",
    "extract_ast_features",
    "extract_features",
    "extract_token_features",
    "iter_corpus_features",
    "iter_corpus_submissions",
    "jaccard",
    "parse_corpus_pair",
    "parse_corpus_submission",
    "score_features",
    "similarity_config_payload",
    "stream_corpus_features",
    "stream_corpus_pairs",
]
