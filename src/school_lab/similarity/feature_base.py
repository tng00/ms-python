"""Shared feature construction helpers for token and AST methods."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType

from school_lab.similarity.models import LineSpan, NGram

NGRAM_SIZE = 3
EMPTY_LOCATIONS: Mapping[NGram, LineSpan] = MappingProxyType({})


@dataclass(frozen=True, slots=True)
class FeatureToken:
    key: str
    start_line: int
    end_line: int
    template: bool


def template_line_texts(allowed_template: str) -> frozenset[str]:
    return frozenset(line for line in allowed_template.splitlines() if line.strip())


def template_code_lines(code: str, template_texts: frozenset[str]) -> tuple[int, ...]:
    if not template_texts:
        return ()
    return tuple(
        line_number
        for line_number, line in enumerate(code.splitlines(), start=1)
        if line in template_texts
    )


def code_line_count(code: str) -> int:
    return max(1, len(code.splitlines()))


def _clamp_span(span: LineSpan, max_line: int) -> LineSpan:
    start_line, end_line = span
    start = min(max(1, start_line), max_line)
    end = min(max(1, end_line), max_line)
    if end < start:
        end = start
    return (start, end)


def build_feature_parts(
    tokens: Sequence[FeatureToken],
    *,
    max_line: int,
    ngram_size: int,
) -> tuple[frozenset[NGram], Mapping[NGram, LineSpan], frozenset[NGram]]:
    if ngram_size < 1:
        raise ValueError("ngram_size must be at least 1")
    locations: dict[NGram, LineSpan] = {}
    template_ngrams: set[NGram] = set()
    if len(tokens) >= ngram_size:
        for index in range(len(tokens) - ngram_size + 1):
            group = tokens[index : index + ngram_size]
            key: NGram = tuple(token.key for token in group)
            if key not in locations:
                start = min(token.start_line for token in group)
                end = max(token.end_line for token in group)
                locations[key] = _clamp_span((start, end), max_line)
                if all(token.template for token in group):
                    template_ngrams.add(key)
    return frozenset(locations), MappingProxyType(locations), frozenset(template_ngrams)
