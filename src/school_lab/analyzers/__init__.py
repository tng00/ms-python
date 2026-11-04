"""Built-in analyzers and default registry wiring."""

from school_lab.analysis import AnalyzerRegistry
from school_lab.analyzers.length import LengthAnalyzer
from school_lab.analyzers.template import TemplateAnalyzer


def build_default_registry() -> AnalyzerRegistry:
    registry = AnalyzerRegistry()
    registry.register(LengthAnalyzer.analyzer_id, LengthAnalyzer)
    registry.register(TemplateAnalyzer.analyzer_id, TemplateAnalyzer)
    return registry


__all__ = ["LengthAnalyzer", "TemplateAnalyzer", "build_default_registry"]
