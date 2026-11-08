"""Normalized AST structural features used as the second similarity method."""

import ast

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

_SKIPPED_NODES = (ast.Module, ast.expr_context)


class _NameNormalizer:
    def __init__(self) -> None:
        self._mapping: dict[str, str] = {}

    def normalize(self, value: str) -> str:
        label = self._mapping.get(value)
        if label is None:
            label = f"v{len(self._mapping) + 1}"
            self._mapping[value] = label
        return label


def _node_key(node: ast.AST, normalizer: _NameNormalizer) -> str:
    if isinstance(node, ast.Name):
        return f"Name:{normalizer.normalize(node.id)}"
    if isinstance(node, ast.arg):
        return f"arg:{normalizer.normalize(node.arg)}"
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return f"{type(node).__name__}:{normalizer.normalize(node.name)}"
    if isinstance(node, ast.Attribute):
        return f"Attribute:{normalizer.normalize(node.attr)}"
    if isinstance(node, ast.ExceptHandler) and node.name is not None:
        return f"ExceptHandler:{normalizer.normalize(node.name)}"
    if isinstance(node, ast.keyword):
        if node.arg is None:
            return "keyword:**"
        return f"keyword:{normalizer.normalize(node.arg)}"
    if isinstance(node, ast.alias):
        if node.asname is None:
            return f"alias:{node.name}"
        return f"alias:{node.name}:{normalizer.normalize(node.asname)}"
    if isinstance(node, ast.Constant):
        return f"Constant:{type(node.value).__name__}:{node.value!r}"
    return type(node).__name__


def _node_span(
    node: ast.AST,
    inherited: tuple[int, int],
    max_line: int,
) -> tuple[int, int]:
    start = getattr(node, "lineno", None)
    end = getattr(node, "end_lineno", None)
    if start is None:
        start = inherited[0]
    if end is None:
        end = start if getattr(node, "lineno", None) is not None else inherited[1]
    start = min(max(1, int(start)), max_line)
    end = min(max(start, int(end)), max_line)
    return (start, end)


def _walk_ast(
    node: ast.AST,
    normalizer: _NameNormalizer,
    tokens: list[FeatureToken],
    template_line_set: frozenset[int],
    max_line: int,
    inherited: tuple[int, int],
) -> None:
    span = _node_span(node, inherited, max_line)
    skip = isinstance(node, _SKIPPED_NODES)
    if not skip:
        key = _node_key(node, normalizer)
        template = all(line in template_line_set for line in range(span[0], span[1] + 1))
        tokens.append(
            FeatureToken(
                key=key,
                start_line=span[0],
                end_line=span[1],
                template=template,
            )
        )
    for child in ast.iter_child_nodes(node):
        _walk_ast(
            child,
            normalizer,
            tokens,
            template_line_set,
            max_line,
            span,
        )


def extract_ast_features(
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
        tree = ast.parse(submission.code)
    except SyntaxError as exc:
        location = f" at line {exc.lineno}" if exc.lineno is not None else ""
        error = f"SyntaxError{location}: {exc.msg}"
        tree = None
    except ValueError as exc:
        error = f"AST parse error: {exc}"
        tree = None
    if tree is not None:
        _walk_ast(
            tree,
            _NameNormalizer(),
            tokens,
            template_line_set,
            max_line,
            (1, max_line),
        )
    if error is not None:
        return CodeFeatures(
            submission_id=submission.submission_id,
            student_id=submission.student_id,
            assignment_id=submission.assignment_id,
            method="ast",
            ngram_size=ngram_size,
            ngrams=frozenset(),
            locations=EMPTY_LOCATIONS,
            template_ngrams=frozenset(),
            template_lines=template_lines,
            template_line_count=len(template_texts),
            error=error,
            error_code="syntax_error",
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
        method="ast",
        ngram_size=ngram_size,
        ngrams=ngrams,
        locations=locations,
        template_ngrams=template_ngrams,
        template_lines=template_lines,
        template_line_count=len(template_texts),
    )
