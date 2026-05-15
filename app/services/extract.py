"""Issue summary / severity hint / suspected component extraction from a
call transcript.

v1 is intentionally rules-based — the goal per PRD is "actionable summary"
and the operator reviews everything anyway. Upgrade to an LLM call later
without changing the call signature."""
from __future__ import annotations

import re
from dataclasses import dataclass

# Order matters — checks first match win.
_SEVERITY_RULES = [
    ("high", re.compile(r"\b(urgent|critical|broken|down|cannot|won'?t work|crash|crashed|crashing|outage|emergency)\b", re.I)),
    ("medium", re.compile(r"\b(slow|intermittent|sometimes|flaky|annoying|stuck|stalled|hang|hangs|hanging)\b", re.I)),
]

# Light heuristic — extend as the product grows. Names should match real
# module/service identifiers the operators recognize.
_COMPONENT_RULES = {
    "audio": re.compile(r"\b(audio|sound|microphone|mic|speaker|hear|hearing)\b", re.I),
    "calendar": re.compile(r"\b(calendar|schedule|booking|appointment|meeting)\b", re.I),
    "auth": re.compile(r"\b(login|log[- ]?in|password|sign[- ]?in|otp|authentication)\b", re.I),
    "call": re.compile(r"\b(dial|hang ?up|ringing|connect(ed|ion)?|disconnected)\b", re.I),
    "ui": re.compile(r"\b(button|screen|page|click|tap|interface|display)\b", re.I),
}


@dataclass(frozen=True)
class IssueExtract:
    summary: str
    severity_hint: str  # "high" | "medium" | "low"
    suspected_component: str  # one of _COMPONENT_RULES keys, or "unknown"


def extract_issue(*, transcript: str, hint_summary: str | None = None) -> IssueExtract:
    """Derive (summary, severity, component) from the transcript.

    If hint_summary is supplied (call-service may pre-summarize), prefer it
    over the naive first-N-chars approach."""
    text = (transcript or "").strip()

    if hint_summary:
        summary = hint_summary.strip()
    else:
        summary = _first_sentences(text, max_len=240) or "(no transcript provided)"

    severity = "low"
    for level, rule in _SEVERITY_RULES:
        if rule.search(text):
            severity = level
            break

    component = "unknown"
    for name, rule in _COMPONENT_RULES.items():
        if rule.search(text):
            component = name
            break

    return IssueExtract(summary=summary, severity_hint=severity, suspected_component=component)


def _first_sentences(text: str, *, max_len: int) -> str:
    if not text:
        return ""
    cleaned = re.sub(r"\s+", " ", text).strip()
    if len(cleaned) <= max_len:
        return cleaned
    # Cut at sentence boundary near max_len if possible.
    cutoff = cleaned[:max_len]
    last_period = cutoff.rfind(".")
    if last_period > max_len * 0.6:
        return cutoff[: last_period + 1].strip()
    return cutoff.rstrip() + "…"
