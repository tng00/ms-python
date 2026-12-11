"""Loading external analyzer plugins from Python files listed in a JSON config."""

import importlib.util
import json
import sys
import uuid
from pathlib import Path

from school_lab.analysis import AnalyzerRegistry


class PluginLoadError(RuntimeError):
    """Raised when a plugin file or its configuration cannot be loaded."""


def load_plugin_file(path: Path, registry: AnalyzerRegistry) -> tuple[str, ...]:
    """Load a plugin module and call its ``register(registry)`` function."""
    resolved = path.resolve()
    if not resolved.is_file():
        raise PluginLoadError(f"Plugin file {resolved} does not exist")
    module_name = f"school_lab_plugin_{uuid.uuid4().hex}"
    spec = importlib.util.spec_from_file_location(module_name, resolved)
    if spec is None or spec.loader is None:
        raise PluginLoadError(f"Cannot create module spec for plugin {resolved}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except Exception as exc:
        sys.modules.pop(module_name, None)
        raise PluginLoadError(f"Plugin {resolved} failed to import: {exc}") from exc
    register = getattr(module, "register", None)
    if not callable(register):
        sys.modules.pop(module_name, None)
        raise PluginLoadError(f"Plugin {resolved} must define register(registry)")
    before = set(registry.ids())
    try:
        register(registry)
    except Exception as exc:
        for analyzer_id in set(registry.ids()) - before:
            registry.unregister(analyzer_id)
        sys.modules.pop(module_name, None)
        raise PluginLoadError(f"Plugin {resolved} failed to register: {exc}") from exc
    return tuple(analyzer_id for analyzer_id in registry.ids() if analyzer_id not in before)


def load_plugins_config(path: Path, registry: AnalyzerRegistry) -> tuple[str, ...]:
    """Load every plugin path listed in a JSON array; paths are config-relative."""
    config_path = path.resolve()
    try:
        raw = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PluginLoadError(f"Cannot read plugin config {config_path}: {exc}") from exc
    if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
        raise PluginLoadError(f"Plugin config {config_path} must be a JSON array of paths")
    loaded: list[str] = []
    for item in raw:
        plugin_path = (config_path.parent / item).resolve()
        loaded.extend(load_plugin_file(plugin_path, registry))
    return tuple(loaded)
