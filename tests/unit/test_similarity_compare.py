import math

import pytest

from school_lab.models import Assignment
from school_lab.similarity.ast_features import extract_ast_features
from school_lab.similarity.compare import compare_features, jaccard, score_features
from school_lab.similarity.models import CodeFeatures, CorpusSubmission
from school_lab.similarity.token_features import extract_token_features

ASSIGNMENT = Assignment(
    assignment_id="lab-1",
    allowed_template="def solve():\n    return result\n",
    requirements=("Implement solve",),
)
CUSTOM_ASSIGNMENT = Assignment(
    assignment_id="lab-1",
    allowed_template="def placeholder():\n    return 0\n",
    requirements=("Implement solve",),
)


def submission(
    code: str,
    *,
    submission_id: str,
    student_id: str,
    assignment_id: str = "lab-1",
    family_id: str = "fam-a",
) -> CorpusSubmission:
    return CorpusSubmission(
        submission_id=submission_id,
        student_id=student_id,
        assignment_id=assignment_id,
        family_id=family_id,
        split="tuning",
        variant="original",
        derived_from=None,
        provenance="synthetic test fixture",
        code=code,
    )


def token_features(
    code: str,
    *,
    submission_id: str,
    student_id: str,
    assignment_id: str = "lab-1",
    assignment: Assignment = ASSIGNMENT,
) -> CodeFeatures:
    return extract_token_features(
        submission(
            code,
            submission_id=submission_id,
            student_id=student_id,
            assignment_id=assignment_id,
        ),
        assignment,
    )


def test_jaccard_edge_cases() -> None:
    empty: frozenset[tuple[str, ...]] = frozenset()
    assert jaccard(empty, empty) is None
    assert jaccard(empty, {("a",)}) == 0.0
    assert jaccard({("a",), ("b",)}, {("a",), ("b",)}) == 1.0
    assert jaccard({("a",), ("b",)}, {("b",), ("c",)}) == pytest.approx(1 / 3)


def test_exact_copy_has_maximum_similarity_and_bounded_evidence() -> None:
    code = (
        "def solve():\n"
        "    values = [1, 2, 3]\n"
        "    total = 0\n"
        "    for v in values:\n"
        "        total += v\n"
        "    return total\n"
    )
    left = token_features(code, submission_id="sub-a", student_id="student-a")
    right = token_features(code, submission_id="sub-b", student_id="student-b")
    pair = compare_features(left, right, threshold=0.5, max_evidence=4)
    assert pair.score == 1.0
    assert pair.status == "ok"
    assert pair.method == "token"
    assert pair.review_required is True
    assert pair.evidence
    assert len(pair.evidence) <= 8
    line_count = len(code.splitlines())
    for item in pair.evidence:
        assert item.field == "code"
        assert item.submission_id in {"sub-a", "sub-b"}
        assert 1 <= item.start_line <= item.end_line <= line_count
    assert pair.template.left_template_lines == (1,)
    assert pair.template.right_template_lines == (1,)
    assert pair.template.shared_ngram_count == len(left.ngrams)
    assert "Jaccard=1.000" in pair.explanation


def test_exact_copy_ast_has_maximum_similarity() -> None:
    code = (
        "def solve():\n"
        "    values = [1, 2, 3]\n"
        "    total = 0\n"
        "    for v in values:\n"
        "        total += v\n"
        "    return total\n"
    )
    left = extract_ast_features(
        submission(code, submission_id="sub-a", student_id="student-a"),
        ASSIGNMENT,
    )
    right = extract_ast_features(
        submission(code, submission_id="sub-b", student_id="student-b"),
        ASSIGNMENT,
    )
    pair = compare_features(left, right, threshold=1.0)
    assert pair.score == 1.0
    assert pair.review_required is True
    assert pair.method == "ast"


@pytest.mark.parametrize("method", ["token", "ast"])
def test_common_template_is_explained_and_not_an_accusation(method: str) -> None:
    code = "def solve():\n    return result\n"
    extractor = extract_token_features if method == "token" else extract_ast_features
    left = extractor(
        submission(code, submission_id="sub-a", student_id="student-a"),
        ASSIGNMENT,
    )
    right = extractor(
        submission(code, submission_id="sub-b", student_id="student-b"),
        ASSIGNMENT,
    )
    pair = compare_features(left, right, threshold=0.5)
    assert pair.score == 1.0
    assert pair.template.template_explained is True
    assert pair.template.shared_ngram_count == pair.template.shared_template_ngram_count
    assert pair.template.shared_template_ngram_count > 0
    assert pair.review_required is False
    assert "allowed template" in pair.explanation
    assert "not evidence of derivation" in pair.explanation


def test_partial_template_overlap_is_explicitly_counted() -> None:
    left_code = "def solve():\n    return result\n    value = 1\n"
    right_code = "def solve():\n    return result\n    value = 1\n"
    left = token_features(left_code, submission_id="sub-a", student_id="student-a")
    right = token_features(right_code, submission_id="sub-b", student_id="student-b")
    pair = compare_features(left, right, threshold=0.5)
    assert pair.score == 1.0
    assert pair.template.shared_template_ngram_count > 0
    assert pair.template.shared_template_ngram_count < pair.template.shared_ngram_count
    assert pair.template.template_explained is False
    assert pair.review_required is True
    assert "shared features are template-only" in pair.explanation


def test_template_lines_without_template_ngrams_are_reported() -> None:
    template_assignment = Assignment(
        assignment_id="lab-1",
        allowed_template="    pass\n",
        requirements=("Requirement",),
    )
    left = token_features(
        "def solve():\n    pass\n    return 1\n",
        submission_id="sub-a",
        student_id="student-a",
        assignment=template_assignment,
    )
    right = token_features(
        "def solve():\n    pass\n    return 2\n",
        submission_id="sub-b",
        student_id="student-b",
        assignment=template_assignment,
    )
    pair = compare_features(left, right, threshold=0.5)
    assert pair.template.left_template_lines == (2,)
    assert pair.template.shared_ngram_count > 0
    assert pair.template.shared_template_ngram_count == 0
    assert "do not explain" in pair.explanation


def test_empty_feature_union_is_insufficient_data() -> None:
    left = extract_ast_features(
        submission("", submission_id="sub-a", student_id="student-a"),
        ASSIGNMENT,
    )
    right = extract_ast_features(
        submission("", submission_id="sub-b", student_id="student-b"),
        ASSIGNMENT,
    )
    pair = compare_features(left, right, threshold=0.5)
    assert pair.score is None
    assert pair.status == "insufficient_data"
    assert pair.evidence == ()
    assert pair.review_required is False
    assert "insufficient data" in pair.explanation
    assert "score=null" in pair.explanation


def test_ast_syntax_error_returns_explicit_undefined_result() -> None:
    invalid = "def broken(value):\n    return value +\n"
    left = extract_ast_features(
        submission(invalid, submission_id="sub-a", student_id="student-a"),
        ASSIGNMENT,
    )
    right = extract_ast_features(
        submission(invalid, submission_id="sub-b", student_id="student-b"),
        ASSIGNMENT,
    )
    pair = compare_features(left, right, threshold=0.5)
    assert pair.score is None
    assert pair.status == "syntax_error"
    assert pair.evidence == ()
    assert pair.review_required is False
    assert "sub-a: SyntaxError" in pair.explanation
    assert "sub-b: SyntaxError" in pair.explanation
    assert pair.explanation.endswith("(score=null).")


def test_mixed_valid_and_invalid_ast_reports_error() -> None:
    valid = extract_ast_features(
        submission("x = 1\n", submission_id="sub-a", student_id="student-a"),
        ASSIGNMENT,
    )
    invalid = extract_ast_features(
        submission("x = (\n", submission_id="sub-b", student_id="student-b"),
        ASSIGNMENT,
    )
    pair = compare_features(valid, invalid, threshold=0.5)
    assert pair.score is None
    assert pair.status == "syntax_error"
    assert "sub-b: SyntaxError" in pair.explanation


def test_tokenize_error_returns_explicit_undefined_result() -> None:
    left = token_features("x = (\n", submission_id="sub-a", student_id="student-a")
    right = token_features("y = 1\n", submission_id="sub-b", student_id="student-b")
    pair = compare_features(left, right, threshold=0.5)
    assert pair.score is None
    assert pair.status == "tokenize_error"
    assert pair.evidence == ()
    assert pair.review_required is False
    assert "Tokenize failed" in pair.explanation


def test_compare_rejects_invalid_pairs_and_parameters() -> None:
    left = token_features("x = 1\n", submission_id="sub-a", student_id="student-a")
    right = token_features("y = 2\n", submission_id="sub-b", student_id="student-b")
    same_id = token_features("x = 1\n", submission_id="sub-a", student_id="student-b")
    same_student = token_features("y = 1\n", submission_id="sub-b", student_id="student-a")
    other_assignment = token_features(
        "x = 1\n",
        submission_id="sub-c",
        student_id="student-c",
        assignment_id="lab-2",
    )
    ast_features = extract_ast_features(
        submission("x = 1\n", submission_id="sub-d", student_id="student-d"),
        ASSIGNMENT,
    )
    with pytest.raises(ValueError, match="itself"):
        compare_features(left, same_id, threshold=0.5)
    with pytest.raises(ValueError, match="same student"):
        compare_features(left, same_student, threshold=0.5)
    with pytest.raises(ValueError, match="different assignments"):
        compare_features(left, other_assignment, threshold=0.5)
    with pytest.raises(ValueError, match="different methods"):
        compare_features(left, ast_features, threshold=0.5)
    for invalid_threshold in (-0.1, 1.1, math.nan, math.inf):
        with pytest.raises(ValueError, match="threshold"):
            compare_features(left, right, threshold=invalid_threshold)
    with pytest.raises(ValueError, match="max_evidence"):
        compare_features(left, right, threshold=0.5, max_evidence=0)


def test_template_only_different_assignment_pair_is_rejected() -> None:
    lab2 = Assignment(
        assignment_id="lab-2",
        allowed_template="def main():\n    pass\n",
        requirements=("Implement main",),
    )
    left = token_features(
        "def main():\n    pass\n",
        submission_id="sub-a",
        student_id="student-a",
        assignment_id="lab-2",
        assignment=lab2,
    )
    right = token_features(
        "def solve():\n    return result\n",
        submission_id="sub-b",
        student_id="student-b",
    )
    with pytest.raises(ValueError, match="different assignments"):
        compare_features(left, right, threshold=0.5)


def test_score_features_matches_compare_scores_and_statuses() -> None:
    exact_left = token_features(
        "x = 1\n",
        submission_id="sub-a",
        student_id="student-a",
    )
    exact_right = token_features(
        "x = 1\n",
        submission_id="sub-b",
        student_id="student-b",
    )
    empty_left = extract_ast_features(
        submission("", submission_id="sub-a", student_id="student-a"),
        ASSIGNMENT,
    )
    empty_right = extract_ast_features(
        submission("", submission_id="sub-b", student_id="student-b"),
        ASSIGNMENT,
    )
    broken_left = extract_ast_features(
        submission("def broken(:\n", submission_id="sub-a", student_id="student-a"),
        ASSIGNMENT,
    )
    broken_right = extract_ast_features(
        submission("def broken(:\n", submission_id="sub-b", student_id="student-b"),
        ASSIGNMENT,
    )
    tokenize_left = token_features(
        "x = (\n",
        submission_id="sub-a",
        student_id="student-a",
    )
    tokenize_right = token_features(
        "y = 1\n",
        submission_id="sub-b",
        student_id="student-b",
    )
    for left, right, expected_status in (
        (exact_left, exact_right, "ok"),
        (empty_left, empty_right, "insufficient_data"),
        (broken_left, broken_right, "syntax_error"),
        (tokenize_left, tokenize_right, "tokenize_error"),
    ):
        score, status = score_features(left, right)
        pair = compare_features(left, right, threshold=0.5)
        assert status == pair.status == expected_status
        assert score == pair.score
    assert score_features(exact_left, exact_right) == (1.0, "ok")
    assert score_features(empty_left, empty_right) == (None, "insufficient_data")
    assert score_features(broken_left, broken_right) == (None, "syntax_error")
    assert score_features(tokenize_left, tokenize_right) == (None, "tokenize_error")
    with pytest.raises(ValueError, match="itself"):
        score_features(exact_left, exact_left)
    same_student = token_features(
        "x = 1\n",
        submission_id="sub-b",
        student_id="student-a",
    )
    with pytest.raises(ValueError, match="same student"):
        score_features(exact_left, same_student)
