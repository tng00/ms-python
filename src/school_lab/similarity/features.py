"""Feature extraction dispatch for the two similarity methods."""

from school_lab.models import Assignment
from school_lab.similarity.ast_features import extract_ast_features
from school_lab.similarity.feature_base import NGRAM_SIZE
from school_lab.similarity.models import CodeFeatures, CorpusSubmission, Method
from school_lab.similarity.token_features import extract_token_features

__all__ = [
    "extract_ast_features",
    "extract_features",
    "extract_token_features",
]


def extract_features(
    submission: CorpusSubmission,
    assignment: Assignment,
    *,
    method: Method = "token",
    ngram_size: int = NGRAM_SIZE,
) -> CodeFeatures:
    if method == "token":
        return extract_token_features(
            submission,
            assignment,
            ngram_size=ngram_size,
        )
    if method == "ast":
        return extract_ast_features(
            submission,
            assignment,
            ngram_size=ngram_size,
        )
    raise ValueError(f"Unknown similarity method: {method!r}")
