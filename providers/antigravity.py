"""Antigravity CLI or a user-provided JSON export or quota service."""

from .agy import fetch_agy, read_windows
from .base import Reading, Source, fetch_json

__all__ = ["fetch", "read_windows"]


def fetch(source: Source) -> Reading:
    if source.mode in ("antigravity", "agy"):
        return fetch_agy(source.path)
    return fetch_json(source)
