"""Token baseline features built with the standard tokenize module."""

import io
import tokenize

from school_lab.models import Assignment
from school_lab.similarity.feature_base import (
    EMPTY_LOCATIONS,
    NGRAM_SIZE,
    FeatureToken,
    build_feature_parts,
    code_line_count,
    template_code_lines,
    template_line_texts,
)
from school_lab.similarity.models import CodeFeatures, CorpusSubmission

_SERVICE_TOKENS = frozenset(
    {
        tokenize.ENCODING,
        tokenize.ENDMARKER,
        tokenize.NEWLINE,
        tokenize.NL,
        tokenize.INDENT,
        tokenize.DEDENT,
        tokenize.COMMENT,
    }
)


def _token_key(token_type: int, text: str) -> str:
    name = tokenize.tok_name.get(token_type, str(token_type))
    return f"{name}:{text}"


def extract_token_features(
    submission: CorpusSubmission,
    assignment: Assignment,
    *,
    ngram_size: int = NGRAM_SIZE,
) -> CodeFeatures:
    template_texts = template_line_texts(assignment.allowed_template)
    template_lines = template_code_lines(submission.code, template_texts)
    template_line_set = frozenset(template_lines)
    max_line = code_line_count(submission.code)
    tokens: list[FeatureToken] = []
    error: str | None = None
    try:
        stream = io.StringIO(submission.code)
        for token in tokenize.generate_tokens(stream.readline):
            if token.type in _SERVICE_TOKENS:
                continue
            if token.type == tokenize.ERRORTOKEN and not token.string.strip():
                continue
            start_line = token.start[0]
            end_line = token.end[0]
            token_lines = range(start_line, end_line + 1)
            is_template = start_line in template_line_set and all(
                line in template_line_set for line in token_lines
            )
            tokens.append(
                FeatureToken(
                    key=_token_key(token.type, token.string),
                    start_line=start_line,
                    end_line=end_line,
                    template=is_template,
                )
            )
    except (tokenize.TokenError, IndentationError, SyntaxError) as exc:
        error = f"Tokenize failed: {exc}"
        tokens = []
    if error is not None:
        return CodeFeatures(
            submission_id=submission.submission_id,
            student_id=submission.student_id,
            assignment_id=submission.assignment_id,
            method="token",
            ngram_size=ngram_size,
            ngrams=frozenset(),
            locations=EMPTY_LOCATIONS,
            template_ngrams=frozenset(),
            template_lines=template_lines,
            template_line_count=len(template_texts),
            error=error,
            error_code="tokenize_error",
        )
    ngrams, locations, template_ngrams = build_feature_parts(
        tokens,
        max_line=max_line,
        ngram_size=ngram_size,
    )
    return CodeFeatures(
        submission_id=submission.submission_id,
        student_id=submission.student_id,
        assignment_id=submission.assignment_id,
        method="token",
        ngram_size=ngram_size,
        ngrams=ngrams,
        locations=locations,
        template_ngrams=template_ngrams,
        template_lines=template_lines,
        template_line_count=len(template_texts),
    )
