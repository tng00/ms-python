import json
from dataclasses import asdict
from datetime import datetime

import pytest

from school_lab.analysis import validate_report
from school_lab.analyzers import LengthAnalyzer, TemplateAnalyzer
from school_lab.hashing import sha256_hex, submission_hash
from school_lab.models import AnalysisContext, AnalysisReport, Submission
from school_lab.ports import Analyzer


@pytest.fixture(params=[LengthAnalyzer, TemplateAnalyzer], ids=["length", "template"])
def analyzer(request: pytest.FixtureRequest) -> Analyzer:
    return request.param()


def test_analyzer_report_matches_contract(
    analyzer: Analyzer,
    submission: Submission,
    context: AnalysisContext,
) -> None:
    report = analyzer.analyze(submission, context)

    assert isinstance(report, AnalysisReport)
    assert report.report_id
    assert report.submission_id == submission.submission_id
    assert report.submission_hash == submission_hash(submission)
    assert report.analyzer_id == analyzer.analyzer_id
    assert report.analyzer_version == analyzer.analyzer_version
    assert report.config_hash == sha256_hex(context.config_payload())
    assert report.created_at
    created_at = datetime.fromisoformat(report.created_at)
    assert created_at.tzinfo is not None
    assert created_at.utcoffset() is not None
    assert isinstance(report.review_required, bool)
    assert report.review_required is False
    assert report.findings
    validate_report(report, submission)


def test_analyzer_report_is_json_serializable(
    analyzer: Analyzer,
    submission: Submission,
    context: AnalysisContext,
) -> None:
    report = analyzer.analyze(submission, context)

    payload = json.loads(json.dumps(asdict(report)))

    assert payload["submission_id"] == submission.submission_id
    assert payload["analyzer_id"] == analyzer.analyzer_id
    assert isinstance(payload["findings"], list)
    for finding in payload["findings"]:
        assert isinstance(finding["evidence"], list)


def test_analyzer_evidence_stays_within_source(
    analyzer: Analyzer,
    submission: Submission,
    context: AnalysisContext,
) -> None:
    report = analyzer.analyze(submission, context)

    for finding in report.findings:
        for evidence in finding.evidence:
            source = submission.code if evidence.field == "code" else submission.text
            line_count = len(source.splitlines())
            assert evidence.submission_id == submission.submission_id
            assert 1 <= evidence.start_line <= evidence.end_line <= line_count


def test_analyzer_findings_are_deterministic(
    analyzer: Analyzer,
    submission: Submission,
    context: AnalysisContext,
) -> None:
    first = analyzer.analyze(submission, context)
    second = analyzer.analyze(submission, context)

    assert first.findings == second.findings
    assert first.submission_hash == second.submission_hash
    assert first.config_hash == second.config_hash
    assert first.review_required == second.review_required


def test_analyzer_config_hash_depends_on_context(
    analyzer: Analyzer,
    submission: Submission,
    context: AnalysisContext,
) -> None:
    baseline = analyzer.analyze(submission, AnalysisContext(assignment=context.assignment))
    stub = analyzer.analyze(
        submission,
        AnalysisContext(assignment=context.assignment, mode="stub"),
    )
    next_version = analyzer.analyze(
        submission,
        AnalysisContext(assignment=context.assignment, config_version="2"),
    )

    assert len({baseline.config_hash, stub.config_hash, next_version.config_hash}) == 3
    validate_report(baseline, submission)
    validate_report(stub, submission)
    validate_report(next_version, submission)
