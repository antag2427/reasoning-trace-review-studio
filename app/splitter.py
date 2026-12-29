import re
from dataclasses import dataclass

SPLITTER_VERSION = "deterministic-1.0"
_MARKER = re.compile(r"^\s*(?:(?:step\s*)?\d+[.)、:]|[-*•])\s+", re.IGNORECASE)


@dataclass(frozen=True)
class SplitResult:
    steps: list[str]
    method: str
    confidence: str
    diagnostics: list[str]


def split_trace(raw_text: str) -> SplitResult:
    """Deterministically split explicit numbered/bulleted lines or paragraphs.

    This is a formatting heuristic, not a semantic reasoning-step detector.
    """
    if not isinstance(raw_text, str) or not raw_text.strip():
        raise ValueError("Trace text must not be empty.")
    text = raw_text.replace("\r\n", "\n").replace("\r", "\n").strip()
    lines = [line.strip() for line in text.split("\n")]
    nonempty = [line for line in lines if line]
    marked = [bool(_MARKER.match(line)) for line in nonempty]
    if nonempty and all(marked):
        steps = [_MARKER.sub("", line, count=1).strip() for line in nonempty]
        method, confidence = "numbered_or_bulleted_lines", "high"
    elif len(nonempty) > 1 and any(marked):
        steps, current = [], []
        for line in lines:
            if not line:
                if current:
                    steps.append(" ".join(current).strip()); current = []
                continue
            if _MARKER.match(line):
                if current:
                    steps.append(" ".join(current).strip())
                current = [_MARKER.sub("", line, count=1).strip()]
            else:
                current.append(line)
        if current:
            steps.append(" ".join(current).strip())
        method, confidence = "mixed_markers_and_paragraphs", "medium"
    else:
        paragraphs = [" ".join(p.splitlines()).strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
        if len(paragraphs) > 1:
            steps, method, confidence = paragraphs, "paragraphs", "medium"
        else:
            # Sentence fallback is deliberately conservative and disclosed.
            sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9$])", text)
            steps = [s.strip() for s in sentences if s.strip()]
            method, confidence = "sentence_fallback", "low"
    steps = [s for s in steps if s]
    if not steps:
        steps = [text]
        method, confidence = "whole_trace_fallback", "low"
    diagnostics = []
    if confidence == "low":
        diagnostics.append("No explicit step markers or paragraph boundaries were found; review this split manually.")
    if len(steps) == 1:
        diagnostics.append("Only one step was detected. The splitter does not infer semantic boundaries.")
    return SplitResult(steps=steps, method=method, confidence=confidence, diagnostics=diagnostics)
