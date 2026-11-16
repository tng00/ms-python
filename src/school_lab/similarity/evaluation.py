"""Fixed-corpus evaluation, threshold selection, and error analysis for Lab 2."""

# ruff: noqa: RUF001

from collections import Counter
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from pathlib import Path

from school_lab.hashing import sha256_hex
from school_lab.ports import AssignmentCatalog
from school_lab.repositories import load_assignments
from school_lab.similarity.compare import compare_features
from school_lab.similarity.corpus import stream_corpus_pairs
from school_lab.similarity.models import (
    POSITIVE_RELATIONS,
    CodeFeatures,
    CorpusPair,
    CorpusSubmission,
    Method,
    SimilarityConfig,
    SimilarityPair,
)
from school_lab.similarity.pipeline import iter_corpus_submissions, stream_corpus_features
from school_lab.similarity.service import (
    SimilarityIndex,
    similarity_config_payload,
)
from school_lab.sources import JsonlSubmissionSource

THRESHOLD_GRID_STEP = 0.01
THRESHOLD_GRID: tuple[float, ...] = tuple(
    round(index * THRESHOLD_GRID_STEP, 2) for index in range(101)
)
THRESHOLD_TIE_BREAK = "max F1; then closest to 0.5; then smaller threshold"
EVALUATION_TARGET = (
    "educational derivation relation: exact_copy, formatting_change, identifier_rename"
)
NEGATIVE_RELATIONS: frozenset[str] = frozenset({"common_template", "independent"})
DEFAULT_EVALUATION_CONFIG_VERSION = "lab2-eval-v1"
DEFAULT_ANALYZER_VERSION = "2.0.0"
DEFAULT_NGRAM_SIZE = 3
DEFAULT_MAX_EVIDENCE = 20


@dataclass(frozen=True, slots=True)
class CorpusValidation:
    submission_count: int
    pair_count: int
    split_submission_counts: tuple[tuple[str, int], ...]
    split_pair_counts: tuple[tuple[str, int], ...]
    relation_counts: tuple[tuple[str, int], ...]
    template_pair_count: int
    tuning_families: tuple[str, ...]
    evaluation_families: tuple[str, ...]
    families_disjoint: bool


@dataclass(frozen=True, slots=True)
class ConfusionCounts:
    true_positive: int
    false_positive: int
    true_negative: int
    false_negative: int


@dataclass(frozen=True, slots=True)
class ClassificationMetrics:
    split: str
    threshold: float
    total_pairs: int
    labeled_positive: int
    labeled_negative: int
    defined: int
    undefined: int
    undefined_share: float
    undefined_by_status: tuple[tuple[str, int], ...]
    predicted_positive: int
    confusion: ConfusionCounts
    precision: float | None
    recall: float | None
    f1: float | None


@dataclass(frozen=True, slots=True)
class ThresholdSelection:
    threshold: float
    grid_step: float
    grid_size: int
    tie_break: str
    tuning_metrics: ClassificationMetrics


@dataclass(frozen=True, slots=True)
class PairEvaluation:
    pair_id: str
    split: str
    derivation_relation: str
    template_only: bool
    expected_positive: bool
    left_submission_id: str
    right_submission_id: str
    assignment_id: str
    score: float | None
    status: str
    template_explained: bool
    shared_ngram_count: int
    shared_template_ngram_count: int
    review_required: bool
    evidence_count: int


@dataclass(frozen=True, slots=True)
class MethodEvaluation:
    method: Method
    config_version: str
    config_hash: str
    selection: ThresholdSelection
    evaluation_metrics: ClassificationMetrics
    pair_results: tuple[PairEvaluation, ...]


@dataclass(frozen=True, slots=True)
class ErrorAnalysisItem:
    case_id: str
    category: str
    method: Method
    pair_id: str
    derivation_relation: str
    template_only: bool
    expected_positive: bool
    predicted_positive: bool
    score: float | None
    status: str
    threshold: float
    template_explained: bool
    shared_ngram_count: int
    shared_template_ngram_count: int
    title: str
    analysis: str


@dataclass(frozen=True, slots=True)
class EvaluationReport:
    schema_id: str
    target_definition: str
    positive_relations: tuple[str, ...]
    negative_relations: tuple[str, ...]
    analyzer_version: str
    config_version: str
    ngram_size: int
    max_evidence: int
    threshold_grid_step: float
    threshold_grid_size: int
    threshold_tie_break: str
    corpus: CorpusValidation
    methods: tuple[MethodEvaluation, ...]
    error_analysis: tuple[ErrorAnalysisItem, ...]


def validate_corpus(
    submissions: Iterable[CorpusSubmission],
    pairs: Iterable[CorpusPair],
    *,
    known_assignments: Iterable[str] | None = None,
) -> CorpusValidation:
    """Validate corpus references and reject family leakage across splits."""
    allowed_assignments = set(known_assignments) if known_assignments is not None else None
    metadata: dict[str, tuple[str, str, str, str]] = {}
    split_submissions: Counter[str] = Counter()
    family_splits: dict[str, set[str]] = {}
    for submission in submissions:
        if submission.submission_id in metadata:
            raise ValueError(f"Duplicate submission_id: {submission.submission_id}")
        if allowed_assignments is not None and submission.assignment_id not in allowed_assignments:
            raise ValueError(
                f"Submission {submission.submission_id} references unknown assignment "
                f"{submission.assignment_id}"
            )
        metadata[submission.submission_id] = (
            submission.assignment_id,
            submission.family_id,
            submission.split,
            submission.student_id,
        )
        split_submissions[submission.split] += 1
        family_splits.setdefault(submission.family_id, set()).add(submission.split)

    leaked = sorted(family for family, splits in family_splits.items() if len(splits) > 1)
    if leaked:
        raise ValueError(f"Family leakage between tuning and evaluation: {', '.join(leaked)}")

    pair_ids: set[str] = set()
    split_pairs: Counter[str] = Counter()
    relation_counts: Counter[str] = Counter()
    template_pair_count = 0
    pair_count = 0
    for pair in pairs:
        if pair.pair_id in pair_ids:
            raise ValueError(f"Duplicate pair_id: {pair.pair_id}")
        pair_ids.add(pair.pair_id)
        left = metadata.get(pair.left_submission_id)
        right = metadata.get(pair.right_submission_id)
        if left is None or right is None:
            missing = pair.left_submission_id if left is None else pair.right_submission_id
            raise ValueError(f"Pair {pair.pair_id} references missing submission {missing}")
        left_assignment, left_family, left_split, left_student = left
        right_assignment, right_family, right_split, right_student = right
        if pair.left_submission_id == pair.right_submission_id:
            raise ValueError(f"Pair {pair.pair_id} compares a submission with itself")
        if left_student == right_student:
            raise ValueError(f"Pair {pair.pair_id} references two submissions by the same student")
        if left_assignment != right_assignment or pair.assignment_id != left_assignment:
            raise ValueError(f"Pair {pair.pair_id} assignment does not match its submissions")
        if left_split != right_split or pair.split != left_split:
            raise ValueError(f"Pair {pair.pair_id} split does not match its submissions")
        if left_family != pair.left_family_id or right_family != pair.right_family_id:
            raise ValueError(f"Pair {pair.pair_id} family_id does not match its submissions")
        if pair.left_family_id == pair.right_family_id:
            if pair.family_id != pair.left_family_id:
                raise ValueError(
                    f"Pair {pair.pair_id} must carry shared family_id for same-family pair"
                )
        elif pair.family_id is not None:
            raise ValueError(f"Pair {pair.pair_id} must have null family_id for cross-family pair")
        pair_count += 1
        split_pairs[pair.split] += 1
        relation_counts[pair.derivation_relation] += 1
        if pair.template_only:
            template_pair_count += 1

    tuning_families = tuple(
        sorted(family for family, splits in family_splits.items() if "tuning" in splits)
    )
    evaluation_families = tuple(
        sorted(family for family, splits in family_splits.items() if "evaluation" in splits)
    )
    return CorpusValidation(
        submission_count=len(metadata),
        pair_count=pair_count,
        split_submission_counts=tuple(sorted(split_submissions.items())),
        split_pair_counts=tuple(sorted(split_pairs.items())),
        relation_counts=tuple(sorted(relation_counts.items())),
        template_pair_count=template_pair_count,
        tuning_families=tuning_families,
        evaluation_families=evaluation_families,
        families_disjoint=not leaked,
    )


def review_decision(result: SimilarityPair, threshold: float) -> bool:
    """Apply the same review rule as compare_features at a different threshold."""
    return (
        result.status == "ok"
        and result.score is not None
        and result.score >= threshold
        and not result.template.template_explained
    )


def compute_metrics(
    split: str,
    threshold: float,
    labeled_results: Iterable[tuple[CorpusPair, SimilarityPair]],
) -> ClassificationMetrics:
    confusion = {"tp": 0, "fp": 0, "tn": 0, "fn": 0}
    undefined_by_status: Counter[str] = Counter()
    total = 0
    labeled_positive = 0
    labeled_negative = 0
    undefined = 0
    for pair, result in labeled_results:
        total += 1
        expected_positive = pair.derivation_relation in POSITIVE_RELATIONS
        if expected_positive:
            labeled_positive += 1
        else:
            labeled_negative += 1
        if result.status != "ok" or result.score is None:
            undefined += 1
            undefined_by_status[result.status] += 1
            continue
        predicted_positive = review_decision(result, threshold)
        if expected_positive and predicted_positive:
            confusion["tp"] += 1
        elif expected_positive:
            confusion["fn"] += 1
        elif predicted_positive:
            confusion["fp"] += 1
        else:
            confusion["tn"] += 1

    tp = confusion["tp"]
    fp = confusion["fp"]
    tn = confusion["tn"]
    fn = confusion["fn"]
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    if tp + fp + fn:
        f1: float | None = 2 * tp / (2 * tp + fp + fn)
    else:
        f1 = None
    undefined_share = undefined / total if total else 0.0
    return ClassificationMetrics(
        split=split,
        threshold=threshold,
        total_pairs=total,
        labeled_positive=labeled_positive,
        labeled_negative=labeled_negative,
        defined=total - undefined,
        undefined=undefined,
        undefined_share=undefined_share,
        undefined_by_status=tuple(sorted(undefined_by_status.items())),
        predicted_positive=tp + fp,
        confusion=ConfusionCounts(
            true_positive=tp,
            false_positive=fp,
            true_negative=tn,
            false_negative=fn,
        ),
        precision=precision,
        recall=recall,
        f1=f1,
    )


def select_review_threshold(
    tuning_results: Iterable[tuple[CorpusPair, SimilarityPair]],
) -> ThresholdSelection:
    """Choose review_required threshold on tuning split using a fixed grid."""
    frozen_results = tuple(tuning_results)
    best_threshold = 0.5
    best_key: tuple[float, float, float] | None = None
    for threshold in THRESHOLD_GRID:
        metrics = compute_metrics("tuning", threshold, frozen_results)
        f1 = metrics.f1 if metrics.f1 is not None else 0.0
        key = (f1, -abs(threshold - 0.5), -threshold)
        if best_key is None or key > best_key:
            best_key = key
            best_threshold = threshold
    tuning_metrics = compute_metrics("tuning", best_threshold, frozen_results)
    return ThresholdSelection(
        threshold=best_threshold,
        grid_step=THRESHOLD_GRID_STEP,
        grid_size=len(THRESHOLD_GRID),
        tie_break=THRESHOLD_TIE_BREAK,
        tuning_metrics=tuning_metrics,
    )


def _pair_evaluation(
    pair: CorpusPair,
    result: SimilarityPair,
    threshold: float,
) -> PairEvaluation:
    return PairEvaluation(
        pair_id=pair.pair_id,
        split=pair.split,
        derivation_relation=pair.derivation_relation,
        template_only=pair.template_only,
        expected_positive=pair.derivation_relation in POSITIVE_RELATIONS,
        left_submission_id=pair.left_submission_id,
        right_submission_id=pair.right_submission_id,
        assignment_id=pair.assignment_id,
        score=result.score,
        status=result.status,
        template_explained=result.template.template_explained,
        shared_ngram_count=result.template.shared_ngram_count,
        shared_template_ngram_count=result.template.shared_template_ngram_count,
        review_required=review_decision(result, threshold),
        evidence_count=len(result.evidence),
    )


def _error_item(
    *,
    category: str,
    method: Method,
    pair_result: PairEvaluation,
    threshold: float,
    title: str,
    analysis: str,
) -> ErrorAnalysisItem:
    return ErrorAnalysisItem(
        case_id=f"{method}:{category}:{pair_result.pair_id}",
        category=category,
        method=method,
        pair_id=pair_result.pair_id,
        derivation_relation=pair_result.derivation_relation,
        template_only=pair_result.template_only,
        expected_positive=pair_result.expected_positive,
        predicted_positive=pair_result.review_required,
        score=pair_result.score,
        status=pair_result.status,
        threshold=threshold,
        template_explained=pair_result.template_explained,
        shared_ngram_count=pair_result.shared_ngram_count,
        shared_template_ngram_count=pair_result.shared_template_ngram_count,
        title=title,
        analysis=analysis,
    )


def _format_score(score: float | None) -> str:
    return "null" if score is None else f"{score:.3f}"


def build_error_analysis(
    evaluations: Iterable[MethodEvaluation],
) -> tuple[ErrorAnalysisItem, ...]:
    items: list[ErrorAnalysisItem] = []
    method_order = {"token": 0, "ast": 1}
    ordered = sorted(evaluations, key=lambda evaluation: method_order[evaluation.method])
    for evaluation in ordered:
        threshold = evaluation.selection.threshold
        results = sorted(evaluation.pair_results, key=lambda result: result.pair_id)

        false_negatives = [
            result
            for result in results
            if result.expected_positive
            and result.status == "ok"
            and result.score is not None
            and not result.review_required
        ]
        if false_negatives:
            example = false_negatives[0]
            score = _format_score(example.score)
            items.append(
                _error_item(
                    category="false_negative",
                    method=evaluation.method,
                    pair_result=example,
                    threshold=threshold,
                    title="Ложноотрицательный результат на учебном отношении",
                    analysis=(
                        f"Метод {evaluation.method} не поднял сигнал review_required для пары "
                        f"с отношением {example.derivation_relation}: score={score} ниже "
                        f"выбранного на tuning порога {threshold:.2f}. Это ошибка полноты; "
                        "порог не подбирался по evaluation, поэтому промах честно виден."
                    ),
                )
            )

        false_positives = [
            result for result in results if not result.expected_positive and result.review_required
        ]
        if false_positives:
            example = false_positives[0]
            score = _format_score(example.score)
            items.append(
                _error_item(
                    category="false_positive",
                    method=evaluation.method,
                    pair_result=example,
                    threshold=threshold,
                    title="Ложноположительный результат вне разрешённого шаблона",
                    analysis=(
                        f"Метод {evaluation.method} дал score={score} и review_required=True "
                        f"для независимой пары ({example.derivation_relation}), хотя "
                        f"template_explained=False: совпали {example.shared_ngram_count} "
                        f"признаков, из них только {example.shared_template_ngram_count} "
                        "относятся к разрешённому шаблону. Совпадение общего шаблона и "
                        "похожей обвязки вне шаблона требует ручной проверки, а не вывода "
                        "о нарушении."
                    ),
                )
            )

        template_controls = [
            result for result in results if result.template_only and result.template_explained
        ]
        if template_controls:
            example = template_controls[0]
            score = _format_score(example.score)
            items.append(
                _error_item(
                    category="common_template_control",
                    method=evaluation.method,
                    pair_result=example,
                    threshold=threshold,
                    title="Общий разрешённый шаблон: высокий score без ложного срабатывания",
                    analysis=(
                        f"Пара {example.pair_id} ({example.derivation_relation}) имеет "
                        f"score={score}; общих признаков: {example.shared_ngram_count}, "
                        f"из них в разрешённом шаблоне: {example.shared_template_ngram_count}. "
                        "template_explained=True подавляет review_required. Без отдельного "
                        "учёта шаблона это был бы ложноположительный результат при любом "
                        "пороге не выше 1.0. Это контроль корректности, а не нарушение."
                    ),
                )
            )

        undefined_results = [
            result for result in results if result.status != "ok" or result.score is None
        ]
        if undefined_results:
            example = undefined_results[0]
            if example.status == "syntax_error":
                reason = "AST не смог разобрать код (SyntaxError), поэтому score не определён."
            elif example.status == "insufficient_data":
                reason = "Объединение признаков пусто, поэтому Jaccard не определён."
            else:
                reason = "Токенизация не удалась, поэтому score не определён."
            items.append(
                _error_item(
                    category="undefined_result",
                    method=evaluation.method,
                    pair_result=example,
                    threshold=threshold,
                    title="Неопределённый результат исключён из матрицы ошибок",
                    analysis=(
                        f"Пара {example.pair_id} ({example.derivation_relation}) получила "
                        f"status={example.status}, score=null. {reason} Такая пара не "
                        "считается ни положительной, ни отрицательной в confusion matrix, "
                        "но отдельно учитывается в undefined_share."
                    ),
                )
            )

    return tuple(items)


def _load_index(
    corpus_path: Path,
    catalog: AssignmentCatalog,
    *,
    method: Method,
    ngram_size: int,
) -> SimilarityIndex:
    index = SimilarityIndex()
    for features in stream_corpus_features(
        corpus_path,
        catalog,
        method=method,
        ngram_size=ngram_size,
    ):
        index.add(features)
    return index


def _lookup(index: SimilarityIndex, submission_id: str) -> CodeFeatures:
    features = index.get(submission_id)
    if features is None:
        raise ValueError(f"Features for submission {submission_id} are missing")
    return features


def run_evaluation(
    corpus_path: Path,
    pairs_path: Path,
    assignments_path: Path,
    *,
    config_version: str = DEFAULT_EVALUATION_CONFIG_VERSION,
    analyzer_version: str = DEFAULT_ANALYZER_VERSION,
    ngram_size: int = DEFAULT_NGRAM_SIZE,
    max_evidence: int = DEFAULT_MAX_EVIDENCE,
) -> EvaluationReport:
    """Evaluate token and AST methods on the fixed labeled corpus."""
    catalog = load_assignments(assignments_path)
    templates = {
        assignment.assignment_id: assignment.allowed_template for assignment in catalog.values()
    }
    pairs = list(stream_corpus_pairs(pairs_path))
    with JsonlSubmissionSource(corpus_path) as source:
        validation = validate_corpus(
            iter_corpus_submissions(source),
            pairs,
            known_assignments=templates,
        )

    evaluations: list[MethodEvaluation] = []
    for method in ("token", "ast"):
        index = _load_index(corpus_path, catalog, method=method, ngram_size=ngram_size)
        labeled_results: list[tuple[CorpusPair, SimilarityPair]] = []
        for pair in pairs:
            left = _lookup(index, pair.left_submission_id)
            right = _lookup(index, pair.right_submission_id)
            result = compare_features(
                left,
                right,
                threshold=0.5,
                max_evidence=max_evidence,
            )
            labeled_results.append((pair, result))

        tuning_results = [item for item in labeled_results if item[0].split == "tuning"]
        evaluation_results = [item for item in labeled_results if item[0].split == "evaluation"]
        selection = select_review_threshold(tuning_results)
        evaluation_metrics = compute_metrics(
            "evaluation",
            selection.threshold,
            evaluation_results,
        )
        pair_results = tuple(
            _pair_evaluation(pair, result, selection.threshold)
            for pair, result in evaluation_results
        )
        config = SimilarityConfig(
            method=method,
            ngram_size=ngram_size,
            review_threshold=selection.threshold,
            max_evidence=max_evidence,
            config_version=config_version,
            analyzer_version=analyzer_version,
        )
        config_hash = sha256_hex(similarity_config_payload(config, templates))
        evaluations.append(
            MethodEvaluation(
                method=method,
                config_version=config_version,
                config_hash=config_hash,
                selection=selection,
                evaluation_metrics=evaluation_metrics,
                pair_results=pair_results,
            )
        )

    frozen_evaluations = tuple(evaluations)
    return EvaluationReport(
        schema_id="lab2-evaluation-v1",
        target_definition=EVALUATION_TARGET,
        positive_relations=tuple(sorted(POSITIVE_RELATIONS)),
        negative_relations=tuple(sorted(NEGATIVE_RELATIONS)),
        analyzer_version=analyzer_version,
        config_version=config_version,
        ngram_size=ngram_size,
        max_evidence=max_evidence,
        threshold_grid_step=THRESHOLD_GRID_STEP,
        threshold_grid_size=len(THRESHOLD_GRID),
        threshold_tie_break=THRESHOLD_TIE_BREAK,
        corpus=validation,
        methods=frozen_evaluations,
        error_analysis=build_error_analysis(frozen_evaluations),
    )


def evaluation_payload(report: EvaluationReport) -> dict[str, object]:
    """Convert evaluation report to a JSON-serializable dictionary."""
    return asdict(report)


def format_method_summary(evaluation: MethodEvaluation) -> str:
    metrics = evaluation.evaluation_metrics
    confusion = metrics.confusion
    precision = "undefined" if metrics.precision is None else f"{metrics.precision:.3f}"
    recall = "undefined" if metrics.recall is None else f"{metrics.recall:.3f}"
    f1 = "undefined" if metrics.f1 is None else f"{metrics.f1:.3f}"
    return (
        f"{evaluation.method}: threshold={evaluation.selection.threshold:.2f}, "
        f"TP={confusion.true_positive}, FP={confusion.false_positive}, "
        f"TN={confusion.true_negative}, FN={confusion.false_negative}, "
        f"precision={precision}, recall={recall}, F1={f1}, "
        f"undefined={metrics.undefined}/{metrics.total_pairs} "
        f"({metrics.undefined_share:.3f})"
    )


__all__ = [
    "EVALUATION_TARGET",
    "THRESHOLD_GRID",
    "THRESHOLD_GRID_STEP",
    "THRESHOLD_TIE_BREAK",
    "ClassificationMetrics",
    "ConfusionCounts",
    "CorpusValidation",
    "ErrorAnalysisItem",
    "EvaluationReport",
    "MethodEvaluation",
    "PairEvaluation",
    "ThresholdSelection",
    "build_error_analysis",
    "compute_metrics",
    "evaluation_payload",
    "format_method_summary",
    "review_decision",
    "run_evaluation",
    "select_review_threshold",
    "validate_corpus",
]
