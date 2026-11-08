from dataclasses import FrozenInstanceError

import pytest

from school_lab.models import Assignment
from school_lab.similarity.ast_features import extract_ast_features
from school_lab.similarity.compare import compare_features
from school_lab.similarity.features import extract_features
from school_lab.similarity.models import CorpusSubmission
from school_lab.similarity.token_features import extract_token_features

LAB1_ASSIGNMENT = Assignment(
    assignment_id="lab-1",
    allowed_template="def solve():\n    return result\n",
    requirements=("Implement solve",),
)
CUSTOM_ASSIGNMENT = Assignment(
    assignment_id="lab-1",
    allowed_template="def placeholder():\n    return 0\n",
    requirements=("Implement solve",),
)


def make_submission(
    code: str,
    *,
    submission_id: str = "sub-a",
    student_id: str = "student-a",
    assignment_id: str = "lab-1",
) -> CorpusSubmission:
    return CorpusSubmission(
        submission_id=submission_id,
        student_id=student_id,
        assignment_id=assignment_id,
        family_id="fam-a",
        split="tuning",
        variant="original",
        derived_from=None,
        provenance="synthetic test fixture",
        code=code,
    )


def test_token_features_ignore_comments_spacing_and_blank_lines() -> None:
    original = make_submission("def solve():\n    x = 1 + 2\n    return x\n")
    formatted = make_submission(
        "# a comment\n"
        "def  solve( ):\n"
        "\n"
        "    x=1+2  # inline comment\n"
        "    # another comment\n"
        "    return   x\n",
        submission_id="sub-b",
        student_id="student-b",
    )
    left = extract_token_features(original, CUSTOM_ASSIGNMENT)
    right = extract_token_features(formatted, CUSTOM_ASSIGNMENT)
    assert left.ngrams == right.ngrams
    assert left.error is None
    assert right.error is None
    assert left.ngram_size == 3
    joined = " ".join("|".join(ngram) for ngram in left.ngrams)
    for service in ("COMMENT", "NEWLINE", "INDENT", "DEDENT", "ENDMARKER", "NL", "ENCODING"):
        assert service not in joined
    pair = compare_features(left, right, threshold=0.5)
    assert pair.score == 1.0
    assert pair.status == "ok"


def test_token_three_grams_and_source_locations() -> None:
    submission = make_submission("x = 1\n")
    features = extract_token_features(submission, CUSTOM_ASSIGNMENT)
    assert features.ngrams == {("NAME:x", "OP:=", "NUMBER:1")}
    assert features.locations[("NAME:x", "OP:=", "NUMBER:1")] == (1, 1)
    assert features.template_lines == ()
    assert features.template_ngrams == frozenset()
    assert features.ngram_size == 3


def test_token_features_account_for_template_lines_separately() -> None:
    code = "def solve():\n    return result\n    extra = 1\n"
    submission = make_submission(code)
    features = extract_token_features(submission, LAB1_ASSIGNMENT)
    assert features.template_lines == (1, 2)
    assert features.template_line_count == 2
    assert features.template_ngrams
    assert features.template_ngrams <= features.ngrams
    assert features.template_ngrams != features.ngrams
    all_template_ngrams = [ngram for ngram, (start, end) in features.locations.items() if end <= 2]
    assert features.template_ngrams == frozenset(all_template_ngrams)


def test_template_only_token_features_are_fully_template() -> None:
    submission = make_submission("def solve():\n    return result\n")
    features = extract_token_features(submission, LAB1_ASSIGNMENT)
    assert features.template_lines == (1, 2)
    assert features.ngrams == features.template_ngrams
    assert features.ngrams


def test_token_features_handle_tokenize_error() -> None:
    submission = make_submission("x = (\n")
    features = extract_token_features(submission, CUSTOM_ASSIGNMENT)
    assert features.error_code == "tokenize_error"
    assert features.error is not None
    assert "Tokenize failed" in features.error
    assert features.ngrams == frozenset()
    assert features.locations == {}
    assert features.template_ngrams == frozenset()


def test_token_features_keep_tokens_for_syntax_error_code() -> None:
    code = "def broken(value):\n    return value +\n"
    features = extract_token_features(make_submission(code), LAB1_ASSIGNMENT)
    assert features.error is None
    assert features.error_code is None
    assert features.ngrams


def test_ast_features_normalize_identifiers_sequentially() -> None:
    original = (
        "def solve(values):\n"
        "    total = 0\n"
        "    for item in values:\n"
        "        total += item\n"
        "    return total\n"
    )
    renamed = (
        "def calculate(entries):\n"
        "    accumulator = 0\n"
        "    for entry in entries:\n"
        "        accumulator += entry\n"
        "    return accumulator\n"
    )
    left_submission = make_submission(original, submission_id="sub-a", student_id="student-a")
    right_submission = make_submission(renamed, submission_id="sub-b", student_id="student-b")
    left = extract_ast_features(left_submission, CUSTOM_ASSIGNMENT)
    right = extract_ast_features(right_submission, CUSTOM_ASSIGNMENT)
    assert left.ngrams == right.ngrams
    assert left.ngrams
    rendered = " ".join("|".join(ngram) for ngram in left.ngrams)
    assert "solve" not in rendered
    assert "values" not in rendered
    assert "Name:v" in rendered
    pair = compare_features(left, right, threshold=0.5)
    assert pair.score == 1.0
    token_pair = compare_features(
        extract_token_features(left_submission, CUSTOM_ASSIGNMENT),
        extract_token_features(right_submission, CUSTOM_ASSIGNMENT),
        threshold=0.5,
    )
    assert token_pair.score is not None
    assert token_pair.score < 1.0


def test_ast_features_normalize_all_identifier_positions() -> None:
    original = (
        "import math\n"
        "import json as js\n"
        "class Box:\n"
        "    def __init__(self, value):\n"
        "        self.value = value\n"
        "    def compute(self, items):\n"
        "        try:\n"
        "            total = sum(item for item in items if item > self.value)\n"
        "        except ValueError as error:\n"
        "            return 0\n"
        "        result = sorted(items, key=lambda x: -x, reverse=True)\n"
        "        return total + len(result) + math.floor(1) + js.dumps({})\n"
    )
    renamed = (
        "import math\n"
        "import json as codec\n"
        "class Container:\n"
        "    def __init__(self, amount):\n"
        "        self.amount = amount\n"
        "    def compute(self, entries):\n"
        "        try:\n"
        "            aggregate = sum(entry for entry in entries if entry > self.amount)\n"
        "        except ValueError as failure:\n"
        "            return 0\n"
        "        ordered = sorted(entries, key=lambda value: -value, reverse=True)\n"
        "        return aggregate + len(ordered) + math.floor(1) + codec.dumps({})\n"
    )
    left = extract_ast_features(
        make_submission(original, submission_id="sub-a", student_id="student-a"),
        CUSTOM_ASSIGNMENT,
    )
    right = extract_ast_features(
        make_submission(renamed, submission_id="sub-b", student_id="student-b"),
        CUSTOM_ASSIGNMENT,
    )
    assert left.error is None
    assert right.error is None
    assert left.ngrams == right.ngrams
    assert compare_features(left, right, threshold=0.5).score == 1.0


def test_ast_features_are_sensitive_to_structure_and_constants() -> None:
    first = extract_ast_features(
        make_submission("def solve():\n    return 1\n", submission_id="sub-a"),
        CUSTOM_ASSIGNMENT,
    )
    different_constant = extract_ast_features(
        make_submission(
            "def solve():\n    return 2\n",
            submission_id="sub-b",
            student_id="student-b",
        ),
        CUSTOM_ASSIGNMENT,
    )
    different_structure = extract_ast_features(
        make_submission(
            "def solve():\n    value = 1\n    return value\n",
            submission_id="sub-c",
            student_id="student-b",
        ),
        CUSTOM_ASSIGNMENT,
    )
    assert first.ngrams != different_constant.ngrams
    assert first.ngrams != different_structure.ngrams
    assert (
        compare_features(
            first,
            different_constant,
            threshold=0.5,
        ).score
        is not None
    )
    assert compare_features(first, different_constant, threshold=0.5).score < 1.0


def test_ast_features_report_syntax_error_with_location() -> None:
    code = "def broken(value):\n    return value +\n"
    features = extract_ast_features(make_submission(code), LAB1_ASSIGNMENT)
    assert features.error_code == "syntax_error"
    assert features.error is not None
    assert features.error.startswith("SyntaxError at line 2:")
    assert features.ngrams == frozenset()
    assert features.locations == {}
    assert features.template_lines == ()


def test_ast_features_report_ast_parse_value_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail_parse(_code: str) -> None:
        raise ValueError("null bytes")

    monkeypatch.setattr("school_lab.similarity.ast_features.ast.parse", fail_parse)
    features = extract_ast_features(make_submission("x = 1\n"), CUSTOM_ASSIGNMENT)
    assert features.error_code == "syntax_error"
    assert features.error == "AST parse error: null bytes"
    assert features.ngrams == frozenset()


def test_ast_features_empty_code_has_empty_feature_union() -> None:
    features = extract_ast_features(make_submission(""), CUSTOM_ASSIGNMENT)
    assert features.error is None
    assert features.ngrams == frozenset()
    assert features.locations == {}
    assert features.template_ngrams == frozenset()


def test_ast_features_keep_template_attribution_conservative() -> None:
    template_only = extract_ast_features(
        make_submission("def solve():\n    return result\n"),
        LAB1_ASSIGNMENT,
    )
    with_extra = extract_ast_features(
        make_submission("def solve():\n    return result\n    extra = 1\n"),
        LAB1_ASSIGNMENT,
    )
    assert template_only.ngrams == template_only.template_ngrams
    assert template_only.template_ngrams
    assert with_extra.template_lines == (1, 2)
    assert with_extra.template_ngrams == frozenset()


def test_empty_allowed_template_has_no_template_lines() -> None:
    assignment = Assignment(
        assignment_id="lab-1",
        allowed_template="   \n",
        requirements=("Requirement",),
    )
    features = extract_token_features(make_submission("x = 1\n"), assignment)
    assert features.template_lines == ()
    assert features.template_line_count == 0
    assert features.template_ngrams == frozenset()


def test_feature_builder_rejects_invalid_ngram_size() -> None:
    submission = make_submission("x = 1\n")
    with pytest.raises(ValueError, match="ngram_size"):
        extract_token_features(submission, CUSTOM_ASSIGNMENT, ngram_size=0)
    with pytest.raises(ValueError, match="ngram_size"):
        extract_ast_features(submission, CUSTOM_ASSIGNMENT, ngram_size=0)


def test_extract_features_dispatches_and_rejects_unknown_method() -> None:
    submission = make_submission("x = 1\n")
    token = extract_features(submission, CUSTOM_ASSIGNMENT, method="token")
    ast_features = extract_features(submission, CUSTOM_ASSIGNMENT, method="ast")
    assert token.method == "token"
    assert ast_features.method == "ast"
    with pytest.raises(ValueError, match="Unknown similarity method"):
        extract_features(submission, CUSTOM_ASSIGNMENT, method="other")  # type: ignore[arg-type]


def test_code_features_are_frozen() -> None:
    features = extract_token_features(make_submission("x = 1\n"), CUSTOM_ASSIGNMENT)
    with pytest.raises(FrozenInstanceError):
        features.submission_id = "other"  # type: ignore[misc]
    with pytest.raises(TypeError):
        features.locations[("x",)] = (1, 1)  # type: ignore[index]
