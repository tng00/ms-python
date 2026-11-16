import pytest

from school_lab.models import Evidence
from school_lab.similarity.evaluation import (
    ClassificationMetrics,
    ConfusionCounts,
    MethodEvaluation,
    PairEvaluation,
    ThresholdSelection,
    _lookup,
    build_error_analysis,
    compute_metrics,
    format_method_summary,
    review_decision,
    select_review_threshold,
    validate_corpus,
)
from school_lab.similarity.models import (
    CorpusPair,
    CorpusSubmission,
    SimilarityPair,
    TemplateInfo,
)
from school_lab.similarity.service import SimilarityIndex


def submission(
    submission_id: str,
    *,
    student_id: str | None = None,
    assignment_id: str = "lab-1",
    family_id: str = "fam-01",
    split: str = "tuning",
) -> CorpusSubmission:
    return CorpusSubmission(
        submission_id=submission_id,
        student_id=student_id or f"student-{submission_id}",
        assignment_id=assignment_id,
        family_id=family_id,
        split=split,  # type: ignore[arg-type]
        variant="original",
        derived_from=None,
        provenance="synthetic test fixture",
        code="x = 1\n",
    )


def pair(
    pair_id: str,
    left: str,
    right: str,
    *,
    left_family: str = "fam-01",
    right_family: str = "fam-01",
    family_id: str | None = "fam-01",
    assignment_id: str = "lab-1",
    split: str = "tuning",
    relation: str = "exact_copy",
    template_only: bool = False,
) -> CorpusPair:
    return CorpusPair(
        pair_id=pair_id,
        left_submission_id=left,
        right_submission_id=right,
        assignment_id=assignment_id,
        family_id=family_id,
        left_family_id=left_family,
        right_family_id=right_family,
        split=split,  # type: ignore[arg-type]
        derivation_relation=relation,  # type: ignore[arg-type]
        template_only=template_only,
        provenance="synthetic test fixture",
    )


def result(
    score: float | None,
    *,
    status: str = "ok",
    template_explained: bool = False,
) -> SimilarityPair:
    return SimilarityPair(
        left_submission_id="left",
        right_submission_id="right",
        assignment_id="lab-1",
        method="token",
        score=score,
        status=status,  # type: ignore[arg-type]
        evidence=(),
        template=TemplateInfo(
            template_line_count=2,
            left_template_lines=(),
            right_template_lines=(),
            shared_ngram_count=3,
            shared_template_ngram_count=3 if template_explained else 0,
            template_explained=template_explained,
        ),
        explanation="synthetic",
        review_required=False,
    )


def test_validate_corpus_accepts_consistent_disjoint_data() -> None:
    submissions = [
        submission("t1", family_id="fam-t1", split="tuning"),
        submission("t2", family_id="fam-t2", split="tuning"),
        submission("e1", family_id="fam-e1", split="evaluation"),
        submission("e2", family_id="fam-e2", split="evaluation"),
    ]
    pairs = [
        pair(
            "p1",
            "t1",
            "t2",
            left_family="fam-t1",
            right_family="fam-t2",
            family_id=None,
            relation="independent",
        ),
        pair(
            "p2",
            "e1",
            "e2",
            left_family="fam-e1",
            right_family="fam-e2",
            family_id=None,
            split="evaluation",
            relation="common_template",
            template_only=True,
        ),
    ]
    validation = validate_corpus(submissions, pairs, known_assignments={"lab-1"})
    assert validation.submission_count == 4
    assert validation.pair_count == 2
    assert validation.split_submission_counts == (("evaluation", 2), ("tuning", 2))
    assert validation.split_pair_counts == (("evaluation", 1), ("tuning", 1))
    assert validation.relation_counts == (("common_template", 1), ("independent", 1))
    assert validation.template_pair_count == 1
    assert validation.tuning_families == ("fam-t1", "fam-t2")
    assert validation.evaluation_families == ("fam-e1", "fam-e2")
    assert validation.families_disjoint is True


def test_validate_corpus_rejects_family_leakage() -> None:
    submissions = [
        submission("t1", family_id="fam-shared", split="tuning"),
        submission("e1", family_id="fam-shared", split="evaluation"),
    ]
    with pytest.raises(ValueError, match="Family leakage"):
        validate_corpus(submissions, [])


@pytest.mark.parametrize(
    ("submissions", "pairs", "message"),
    [
        (
            [submission("s1"), submission("s1", student_id="other")],
            [],
            "Duplicate submission_id",
        ),
        (
            [submission("s1", assignment_id="missing")],
            [],
            "unknown assignment",
        ),
        (
            [submission("s1"), submission("s2"), submission("s3")],
            [
                pair("p1", "s1", "s2"),
                pair("p1", "s1", "s3"),
            ],
            "Duplicate pair_id",
        ),
        (
            [submission("s1")],
            [pair("p1", "s1", "missing")],
            "missing submission",
        ),
        (
            [submission("s1")],
            [pair("p1", "s1", "s1")],
            "itself",
        ),
        (
            [submission("s1", student_id="same"), submission("s2", student_id="same")],
            [pair("p1", "s1", "s2")],
            "same student",
        ),
        (
            [submission("s1"), submission("s2", assignment_id="lab-2")],
            [pair("p1", "s1", "s2")],
            "assignment",
        ),
        (
            [submission("s1"), submission("s2", split="evaluation", family_id="fam-02")],
            [pair("p1", "s1", "s2", right_family="fam-02", family_id=None)],
            "split",
        ),
        (
            [submission("s1"), submission("s2", family_id="fam-02")],
            [pair("p1", "s1", "s2")],
            "family_id",
        ),
        (
            [submission("s1"), submission("s2")],
            [pair("p1", "s1", "s2", family_id=None)],
            "shared family_id",
        ),
        (
            [submission("s1"), submission("s2", family_id="fam-02")],
            [pair("p1", "s1", "s2", right_family="fam-02", family_id="fam-01")],
            "null family_id",
        ),
    ],
)
def test_validate_corpus_rejects_inconsistent_data(
    submissions: list[CorpusSubmission],
    pairs: list[CorpusPair],
    message: str,
) -> None:
    with pytest.raises(ValueError, match=message):
        validate_corpus(
            submissions,
            pairs,
            known_assignments={"lab-1", "lab-2"},
        )


def test_review_decision_matches_threshold_and_template_rule() -> None:
    assert review_decision(result(0.8), 0.5) is True
    assert review_decision(result(0.5), 0.5) is True
    assert review_decision(result(0.49), 0.5) is False
    assert review_decision(result(1.0, template_explained=True), 0.0) is False
    assert review_decision(result(None, status="insufficient_data"), 0.0) is False
    assert review_decision(result(None, status="syntax_error"), 0.0) is False


def test_compute_metrics_confusion_undefined_and_rates() -> None:
    labeled_results = [
        (pair("p1", "s1", "s2", relation="exact_copy"), result(1.0)),
        (pair("p2", "s1", "s2", relation="identifier_rename"), result(0.2)),
        (pair("p3", "s1", "s2", relation="independent"), result(0.1)),
        (
            pair("p4", "s1", "s2", relation="common_template", template_only=True),
            result(1.0, template_explained=True),
        ),
        (pair("p5", "s1", "s2", relation="independent"), result(1.0)),
        (pair("p6", "s1", "s2", relation="exact_copy"), result(None, status="syntax_error")),
        (pair("p7", "s1", "s2", relation="independent"), result(None, status="insufficient_data")),
    ]
    metrics = compute_metrics("evaluation", 0.5, labeled_results)
    assert metrics.split == "evaluation"
    assert metrics.threshold == 0.5
    assert metrics.total_pairs == 7
    assert metrics.labeled_positive == 3
    assert metrics.labeled_negative == 4
    assert metrics.defined == 5
    assert metrics.undefined == 2
    assert metrics.undefined_share == pytest.approx(2 / 7)
    assert metrics.undefined_by_status == (
        ("insufficient_data", 1),
        ("syntax_error", 1),
    )
    assert metrics.predicted_positive == 2
    assert metrics.confusion == ConfusionCounts(
        true_positive=1,
        false_positive=1,
        true_negative=2,
        false_negative=1,
    )
    assert metrics.precision == 0.5
    assert metrics.recall == 0.5
    assert metrics.f1 == 0.5


def test_compute_metrics_empty_and_undefined_only() -> None:
    empty = compute_metrics("evaluation", 0.5, [])
    assert empty.total_pairs == 0
    assert empty.defined == 0
    assert empty.undefined_share == 0.0
    assert empty.precision is None
    assert empty.recall is None
    assert empty.f1 is None
    only_undefined = compute_metrics(
        "evaluation",
        0.5,
        [(pair("p1", "s1", "s2"), result(None, status="insufficient_data"))],
    )
    assert only_undefined.undefined == 1
    assert only_undefined.confusion == ConfusionCounts(0, 0, 0, 0)


def test_select_review_threshold_uses_f1_and_tie_break() -> None:
    # Best F1=1 is achieved by thresholds 0.21..0.36; closest to 0.5 is 0.36.
    tuning_results = [
        (pair("p1", "s1", "s2", relation="exact_copy"), result(1.0)),
        (pair("p2", "s1", "s2", relation="formatting_change"), result(1.0)),
        (pair("p3", "s1", "s2", relation="identifier_rename"), result(0.36)),
        (pair("p4", "s1", "s2", relation="independent"), result(0.2)),
        (
            pair("p5", "s1", "s2", relation="common_template", template_only=True),
            result(1.0, template_explained=True),
        ),
    ]
    selection = select_review_threshold(tuning_results)
    assert selection.threshold == 0.36
    assert selection.grid_step == 0.01
    assert selection.grid_size == 101
    assert "closest to 0.5" in selection.tie_break
    assert selection.tuning_metrics.confusion == ConfusionCounts(
        true_positive=3,
        false_positive=0,
        true_negative=2,
        false_negative=0,
    )
    assert selection.tuning_metrics.f1 == 1.0


def test_select_review_threshold_without_positives_defaults_to_center() -> None:
    tuning_results = [
        (pair("p1", "s1", "s2", relation="independent"), result(0.1)),
        (pair("p2", "s1", "s2", relation="independent"), result(0.2)),
    ]
    selection = select_review_threshold(tuning_results)
    assert selection.threshold == 0.5
    assert selection.tuning_metrics.recall is None
    assert selection.tuning_metrics.f1 is None
    assert selection.tuning_metrics.confusion == ConfusionCounts(0, 0, 2, 0)


def test_format_method_summary_handles_undefined_rates() -> None:
    metrics = ClassificationMetrics(
        split="evaluation",
        threshold=0.5,
        total_pairs=0,
        labeled_positive=0,
        labeled_negative=0,
        defined=0,
        undefined=0,
        undefined_share=0.0,
        undefined_by_status=(),
        predicted_positive=0,
        confusion=ConfusionCounts(0, 0, 0, 0),
        precision=None,
        recall=None,
        f1=None,
    )
    evaluation = MethodEvaluation(
        method="token",
        config_version="test",
        config_hash="abc",
        selection=ThresholdSelection(
            threshold=0.5,
            grid_step=0.01,
            grid_size=101,
            tie_break="tie",
            tuning_metrics=metrics,
        ),
        evaluation_metrics=metrics,
        pair_results=(),
    )
    summary = format_method_summary(evaluation)
    assert "precision=undefined" in summary
    assert "recall=undefined" in summary
    assert "F1=undefined" in summary
    assert "TP=0, FP=0, TN=0, FN=0" in summary


def test_pair_evaluation_and_evidence_models_are_serializable() -> None:
    evidence = Evidence(submission_id="s1", field="code", start_line=1, end_line=1)
    pair_eval = PairEvaluation(
        pair_id="p1",
        split="evaluation",
        derivation_relation="independent",
        template_only=False,
        expected_positive=False,
        left_submission_id="s1",
        right_submission_id="s2",
        assignment_id="lab-1",
        score=None,
        status="insufficient_data",
        template_explained=False,
        shared_ngram_count=0,
        shared_template_ngram_count=0,
        review_required=False,
        evidence_count=len((evidence,)),
    )
    assert pair_eval.evidence_count == 1


def test_build_error_analysis_describes_tokenize_error_undefined() -> None:
    metrics = ClassificationMetrics(
        split="evaluation",
        threshold=0.5,
        total_pairs=1,
        labeled_positive=1,
        labeled_negative=0,
        defined=0,
        undefined=1,
        undefined_share=1.0,
        undefined_by_status=(("tokenize_error", 1),),
        predicted_positive=0,
        confusion=ConfusionCounts(0, 0, 0, 0),
        precision=None,
        recall=None,
        f1=None,
    )
    evaluation = MethodEvaluation(
        method="token",
        config_version="test",
        config_hash="abc",
        selection=ThresholdSelection(
            threshold=0.5,
            grid_step=0.01,
            grid_size=101,
            tie_break="tie",
            tuning_metrics=metrics,
        ),
        evaluation_metrics=metrics,
        pair_results=(
            PairEvaluation(
                pair_id="pair-tokenize",
                split="evaluation",
                derivation_relation="exact_copy",
                template_only=False,
                expected_positive=True,
                left_submission_id="s1",
                right_submission_id="s2",
                assignment_id="lab-1",
                score=None,
                status="tokenize_error",
                template_explained=False,
                shared_ngram_count=0,
                shared_template_ngram_count=0,
                review_required=False,
                evidence_count=0,
            ),
        ),
    )
    items = build_error_analysis((evaluation,))
    assert len(items) == 1
    assert items[0].category == "undefined_result"
    assert items[0].status == "tokenize_error"
    assert "Токенизация не удалась" in items[0].analysis


def test_lookup_rejects_missing_submission() -> None:
    with pytest.raises(ValueError, match="missing"):
        _lookup(SimilarityIndex(), "missing")
