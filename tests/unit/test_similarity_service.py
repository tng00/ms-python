from dataclasses import FrozenInstanceError

import pytest

from school_lab.models import Assignment
from school_lab.similarity.compare import compare_features
from school_lab.similarity.models import (
    CodeFeatures,
    CorpusSubmission,
    SimilarityConfig,
)
from school_lab.similarity.service import (
    DEFAULT_THRESHOLDS,
    SimilarityIndex,
    analyze_index,
    similarity_config_payload,
)
from school_lab.similarity.token_features import extract_token_features

LAB1_ASSIGNMENT = Assignment(
    assignment_id="lab-1",
    allowed_template="def solve():\n    return result\n",
    requirements=("Implement solve",),
)
LAB2_ASSIGNMENT = Assignment(
    assignment_id="lab-2",
    allowed_template="def main():\n    pass\n",
    requirements=("Implement main",),
)
TEMPLATES = {
    "lab-1": LAB1_ASSIGNMENT.allowed_template,
    "lab-2": LAB2_ASSIGNMENT.allowed_template,
}


def make_submission(
    code: str,
    *,
    submission_id: str,
    student_id: str,
    assignment_id: str = "lab-1",
) -> CorpusSubmission:
    return CorpusSubmission(
        submission_id=submission_id,
        student_id=student_id,
        assignment_id=assignment_id,
        family_id="fam-test",
        split="tuning",
        variant="original",
        derived_from=None,
        provenance="synthetic test fixture",
        code=code,
    )


def make_features(
    code: str,
    *,
    submission_id: str,
    student_id: str,
    assignment_id: str = "lab-1",
) -> CodeFeatures:
    assignment = LAB1_ASSIGNMENT if assignment_id == "lab-1" else LAB2_ASSIGNMENT
    return extract_token_features(
        make_submission(
            code,
            submission_id=submission_id,
            student_id=student_id,
            assignment_id=assignment_id,
        ),
        assignment,
    )


def _index_of(features: list[CodeFeatures]) -> SimilarityIndex:
    index = SimilarityIndex()
    for item in features:
        index.add(item)
    return index


def test_similarity_config_validation() -> None:
    config = SimilarityConfig()
    assert config.method == "token"
    assert config.ngram_size == 3
    assert config.top_k == 10
    assert config.review_threshold == 0.5
    assert config.config_version == "lab2-v1"
    assert DEFAULT_THRESHOLDS == {"token": 0.5, "ast": 0.5}
    with pytest.raises(FrozenInstanceError):
        config.top_k = 2  # type: ignore[misc]
    invalid_arguments = (
        {"method": "other"},
        {"ngram_size": 0},
        {"top_k": 0},
        {"review_threshold": -0.1},
        {"review_threshold": 1.1},
        {"review_threshold": float("nan")},
        {"review_threshold": float("inf")},
        {"max_evidence": 0},
        {"config_version": "  "},
        {"analyzer_version": ""},
    )
    for kwargs in invalid_arguments:
        with pytest.raises(ValueError):
            SimilarityConfig(**kwargs)  # type: ignore[arg-type]


def test_index_candidates_exclude_self_same_student_and_other_assignments() -> None:
    index = SimilarityIndex()
    a = make_features("x = 1\n", submission_id="sub-a", student_id="student-a")
    b = make_features("x = 1\n", submission_id="sub-b", student_id="student-b")
    a_revision = make_features("x = 1\n", submission_id="sub-a2", student_id="student-a")
    other = make_features(
        "def main():\n    pass\n",
        submission_id="sub-c",
        student_id="student-c",
        assignment_id="lab-2",
    )
    disjoint = make_features("y = 999\n", submission_id="sub-d", student_id="student-d")
    for features in (a, b, a_revision, other, disjoint):
        index.add(features)
    assert len(index) == 5
    assert index.get("sub-a") is a
    assert index.get("missing") is None
    candidates = {
        frozenset(index.all()[position].submission_id for position in pair)
        for pair in index.candidate_pairs()
    }
    assert candidates == {
        frozenset({"sub-a", "sub-b"}),
        frozenset({"sub-a", "sub-d"}),
        frozenset({"sub-a2", "sub-b"}),
        frozenset({"sub-a2", "sub-d"}),
        frozenset({"sub-b", "sub-d"}),
    }
    with pytest.raises(ValueError, match="already indexed"):
        index.add(a)


def test_index_includes_zero_overlap_and_insufficient_data_pairs() -> None:
    index = SimilarityIndex()
    for features in (
        make_features("x = 1\n", submission_id="sub-a", student_id="student-a"),
        make_features("y = 999\n", submission_id="sub-b", student_id="student-b"),
        make_features("", submission_id="sub-empty-1", student_id="student-c"),
        make_features("", submission_id="sub-empty-2", student_id="student-d"),
    ):
        index.add(features)
    full_report = analyze_index(index, SimilarityConfig(top_k=10), TEMPLATES)
    assert full_report.candidate_pairs_evaluated == 6
    assert len(full_report.pairs) == 6
    by_ids = {
        (pair.left_submission_id, pair.right_submission_id): pair for pair in full_report.pairs
    }
    zero_overlap = by_ids[("sub-a", "sub-b")]
    assert zero_overlap.score == 0.0
    assert zero_overlap.status == "ok"
    assert zero_overlap.review_required is False
    empty_pair = by_ids[("sub-empty-1", "sub-empty-2")]
    assert empty_pair.score is None
    assert empty_pair.status == "insufficient_data"
    assert empty_pair.review_required is False
    top_report = analyze_index(index, SimilarityConfig(top_k=3), TEMPLATES)
    assert len(top_report.pairs) == 3
    assert all(pair.status == "ok" for pair in top_report.pairs)
    assert all(pair.score is not None for pair in top_report.pairs)


def test_repeated_student_versions_are_reported_as_revisions() -> None:
    index = SimilarityIndex()
    for features in (
        make_features("x = 1\n", submission_id="sub-a2", student_id="student-a"),
        make_features("x = 1\n", submission_id="sub-a1", student_id="student-a"),
        make_features("x = 1\n", submission_id="sub-b", student_id="student-b"),
        make_features(
            "def main():\n    pass\n",
            submission_id="sub-a3",
            student_id="student-a",
            assignment_id="lab-2",
        ),
    ):
        index.add(features)
    report = analyze_index(index, SimilarityConfig(top_k=10), TEMPLATES)
    assert report.submissions_processed == 4
    assert report.candidate_pairs_evaluated == 2
    assert report.skipped_same_student_pairs == 1
    assert len(report.revisions) == 1
    assert report.revisions[0].assignment_id == "lab-1"
    assert report.revisions[0].student_id == "student-a"
    assert report.revisions[0].submission_ids == ("sub-a1", "sub-a2")
    assert all(
        {pair.left_submission_id, pair.right_submission_id} != {"sub-a1", "sub-a2"}
        for pair in report.pairs
    )
    assert all(
        pair.left_submission_id != pair.right_submission_id and pair.assignment_id == "lab-1"
        for pair in report.pairs
    )


def test_top_k_excludes_self_and_other_assignment_and_is_deterministic() -> None:
    index = SimilarityIndex()
    for features in (
        make_features(
            "def solve():\n    return 1\n",
            submission_id="sub-a",
            student_id="student-a",
        ),
        make_features(
            "def solve():\n    return 1\n",
            submission_id="sub-b",
            student_id="student-b",
        ),
        make_features(
            "def solve():\n    return 1\n",
            submission_id="sub-c",
            student_id="student-c",
        ),
        make_features(
            "def main():\n    pass\n",
            submission_id="sub-d",
            student_id="student-d",
            assignment_id="lab-2",
        ),
        make_features(
            "def main():\n    pass\n",
            submission_id="sub-e",
            student_id="student-e",
            assignment_id="lab-2",
        ),
    ):
        index.add(features)
    config = SimilarityConfig(top_k=2)
    report = analyze_index(index, config, TEMPLATES)
    assert report.method == "token"
    assert report.analyzer_version == "2.0.0"
    assert report.config_version == "lab2-v1"
    assert report.review_threshold == 0.5
    assert len(report.pairs) == 2
    assert [(pair.left_submission_id, pair.right_submission_id) for pair in report.pairs] == [
        ("sub-a", "sub-b"),
        ("sub-a", "sub-c"),
    ]
    assert all(pair.assignment_id == "lab-1" for pair in report.pairs)
    assert all(pair.method == "token" for pair in report.pairs)
    assert report.pairs[0].score == 1.0
    assert report.pairs[0].review_required is True
    assert len(report.pairs[0].evidence) > 0
    assert report.created_at.endswith("+00:00")
    second_report = analyze_index(index, config, TEMPLATES)
    assert second_report.pairs == report.pairs
    assert second_report.config_hash == report.config_hash
    assert second_report.report_id != report.report_id


def test_template_and_config_version_change_report_hash() -> None:
    index = SimilarityIndex()
    index.add(make_features("x = 1\n", submission_id="sub-a", student_id="student-a"))
    index.add(make_features("x = 1\n", submission_id="sub-b", student_id="student-b"))
    base = analyze_index(index, SimilarityConfig(), TEMPLATES)
    changed_template = {**TEMPLATES, "lab-1": "def solve():\n    pass\n"}
    changed_templates_report = analyze_index(index, SimilarityConfig(), changed_template)
    changed_version_report = analyze_index(
        index,
        SimilarityConfig(config_version="lab2-v2"),
        TEMPLATES,
    )
    assert changed_templates_report.config_hash != base.config_hash
    assert changed_templates_report.config_version == base.config_version
    assert changed_version_report.config_hash != base.config_hash
    assert changed_version_report.config_version == "lab2-v2"
    payload = similarity_config_payload(SimilarityConfig(), TEMPLATES)
    assert payload["templates"] == {key: TEMPLATES[key] for key in sorted(TEMPLATES)}
    assert payload["method"] == "token"


def test_template_addition_changes_explained_decision() -> None:
    code = "def solve():\n    pass\n"
    allowed_old = Assignment(
        assignment_id="lab-1",
        allowed_template="def unused():\n    return 0\n",
        requirements=("Requirement",),
    )
    allowed_new = Assignment(
        assignment_id="lab-1",
        allowed_template="def solve():\n    pass\n",
        requirements=("Requirement",),
    )
    old_features = [
        extract_token_features(
            make_submission(
                code,
                submission_id=submission_id,
                student_id=student_id,
            ),
            allowed_old,
        )
        for submission_id, student_id in (("sub-a", "student-a"), ("sub-b", "student-b"))
    ]
    old_pair = compare_features(old_features[0], old_features[1], threshold=0.5)
    assert old_pair.score == 1.0
    assert old_pair.review_required is True
    old_report = analyze_index(
        _index_of(old_features),
        SimilarityConfig(),
        {"lab-1": allowed_old.allowed_template},
    )
    new_index = SimilarityIndex()
    for submission_id, student_id in (("sub-a", "student-a"), ("sub-b", "student-b")):
        new_index.add(
            extract_token_features(
                make_submission(
                    code,
                    submission_id=submission_id,
                    student_id=student_id,
                ),
                allowed_new,
            )
        )
    new_report = analyze_index(
        new_index,
        SimilarityConfig(config_version="lab2-v2"),
        {"lab-1": allowed_new.allowed_template},
    )
    assert new_report.config_version == "lab2-v2"
    assert new_report.config_hash != old_report.config_hash
    assert new_report.pairs[0].score == 1.0
    assert new_report.pairs[0].template.template_explained is True
    assert new_report.pairs[0].review_required is False


def test_analyze_index_builds_full_details_only_for_top_k(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import school_lab.similarity.service as service_module

    index = SimilarityIndex()
    for number in range(4):
        index.add(
            make_features(
                "x = 1\n",
                submission_id=f"sub-{number}",
                student_id=f"student-{number}",
            )
        )
    calls: list[tuple[str, str]] = []
    original = service_module.compare_features

    def tracking_compare(
        left: CodeFeatures,
        right: CodeFeatures,
        *,
        threshold: float,
        max_evidence: int = 20,
    ) -> object:
        calls.append((left.submission_id, right.submission_id))
        return original(
            left,
            right,
            threshold=threshold,
            max_evidence=max_evidence,
        )

    monkeypatch.setattr(service_module, "compare_features", tracking_compare)
    report = analyze_index(index, SimilarityConfig(top_k=2), TEMPLATES)
    assert report.candidate_pairs_evaluated == 6
    assert len(report.pairs) == 2
    assert len(calls) == 2
    assert [pair.left_submission_id for pair in report.pairs] == ["sub-0", "sub-0"]
    assert [pair.right_submission_id for pair in report.pairs] == ["sub-1", "sub-2"]
