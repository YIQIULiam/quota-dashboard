"""Public, synchronous provider API. Call fetch from a worker thread."""

from . import antigravity, codex, mock, opencode, qoder, workbuddy
from .base import Reading, Source, validate_url
from .codex import default_codex_path

__all__ = ["Source", "Reading", "fetch", "default_codex_path", "validate_url"]

_ADAPTERS = {
    "antigravity": antigravity, "codex": codex, "workbuddy": workbuddy,
    "opencode": opencode, "qoder": qoder,
}


def fetch(agent: str, source: Source) -> Reading:
    adapter = _ADAPTERS.get(agent)
    if adapter is None:
        raise ValueError("不支持此工具")
    if source.mode == "mock":
        return mock.fetch(agent)
    # A failed live source must never silently fall back to demo data.
    return adapter.fetch(source)
