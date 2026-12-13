"""Fixed usage samples with countdowns tied to the app's start time."""

import time

from .base import Reading, most_constrained

_START = time.time()

# Percentage used, minutes to first reset, period, group, display label.
_SAMPLES = {
    "antigravity": (
        (18, 3240, "week", "Gemini", "Gemini · 周"),
        (36, 260, "5h", "Gemini", "Gemini · 5h"),
        (29, 6300, "week", "Claude & GPT", "Claude & GPT · 周"),
        (8, 95, "5h", "Claude & GPT", "Claude & GPT · 5h"),
    ),
    "codex": (
        (76, 105, "5h", "", "5 小时"),
        (41, 4450, "week", "", "7 天"),
    ),
}


def _reset(now: float, delay: int, minutes: int) -> float:
    reset = _START + delay * 60
    if reset <= now:
        reset += ((now - reset) // (minutes * 60) + 1) * minutes * 60
    return reset


def fetch(agent: str) -> Reading:
    now = time.time()
    if agent == "workbuddy":
        return Reading(93, _reset(now, 3240, 43200), 930, 1000, "本月", "积分")
    if agent == "opencode":
        return Reading(None, used=128640, unit="tokens", label="今日输入与输出")
    if agent == "qoder":
        return Reading(38, _reset(now, 8120, 43200), 380, 1000, "套餐", "Credits", expires=True)
    return most_constrained([
        Reading(pct, _reset(now, delay, 300 if period == "5h" else 10080),
                label=label, group=group, period=period)
        for pct, delay, period, group, label in _SAMPLES[agent]
    ])
