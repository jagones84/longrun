"""Prompt anti-pattern audit — stale prompt rituals, per CURRENT models.

Source: Lance Martin (Anthropic), "Your Old Prompts Are Making Claude
Worse" (AI Engineer, 2026-11-06): prompts written for older models carry
rituals that now COST quality on frontier models — imposed step-by-step
scaffolding, verification rituals ("double-check your work"), booster
phrases ("you are a world-class expert", "take a deep breath"), rigid
format mandates, and rules that contradict each other. Longrun injects
its core rules and `always: true` skill bodies into EVERY turn, and until
2026-12-17 nothing ever scanned those texts for staleness: the
skill-value review audits skill USE, not the text itself.

This checker is the deterministic half, in the harness/checks contract
(pure, doc-in/verdict-out, CLI is the only adapter):

- `audit(doc)` — doc: {"texts": {name: text, ...}} or {"text": "..."},
  optionally {"patterns": {category: [regex, ...]}} to EXTEND the
  built-in lists for one run, and {"disabled": [category, ...]}.
- Patterns are module constants, like every other checker's phrase lists
  (convergence 2026-12-17, session muse-gaps123: zero checkers load YAML
  config; editability travels in the input doc instead).
- Dead references are NOT re-scanned here: reference integrity already
  has a wired checker (`reference_integrity`, forge `refcheck`).

REPORT-ONLY: a finding is evidence about a text, never a block and never
an edit. Pure: inputs never mutated. Never raises.
"""
from __future__ import annotations

import re

FORMAT = "longrun-prompt-audit/1"

# category -> [(regex, label, advice)] — phrase lists for CURRENT frontier
# models (Martin 2026-11-06). Keep them narrow: a pattern that fires on
# ordinary prose is a false positive factory, not an audit.
PATTERNS = {
    "imposed_step_by_step": [
        (r"step[ -]by[ -]step", "imposed step-by-step scaffolding",
         "frontier models plan internally; imposed steps waste tokens and can cap reasoning — state the goal and the acceptance check instead"),
        (r"let'?s think (step|carefully)", "let's-think ritual",
         "a leftover from pre-reasoning models; remove it"),
        (r"passo (dopo|a) passo", "imposed step-by-step (IT)",
         "come sopra: obiettivo + criterio di accettazione, non la scaletta"),
    ],
    "verification_ritual": [
        (r"double[ -]check( your| the| all)?( work| answer| output)?", "double-check ritual",
         "unverifiable self-verification ritual; replace with a deterministic check (test, pin, oracle) or drop it"),
        (r"make sure (to|you) (verify|double[ -]check|review)", "make-sure-to-verify ritual",
         "name the concrete verification (command + expected result) or drop the sentence"),
        (r"verifica (sempre|di nuovo|attentamente)", "verification ritual (IT)",
         "sostituire con una verifica concreta e misurabile, o togliere"),
    ],
    "booster": [
        (r"you are an? (world[ -]class|expert|senior|elite|top)", "role booster",
         "role inflation no longer moves frontier models; the role belongs in one line of system context, not as a booster"),
        (r"take a deep breath", "deep-breath booster",
         "a 2023-era ritual with no measured effect on current models; remove"),
        (r"i'?ll tip you", "tip booster",
         "no measured effect on current models; remove"),
        (r"sei un (esperto|massimo esperto)", "role booster (IT)",
         "come sopra: ruolo in una riga di contesto, non booster"),
    ],
    "rigid_format": [
        (r"(always|never) (respond|reply|answer|format)\b[^.\n]{0,60}\b(always|never|must)\b",
         "rigid format mandate",
         "absolute format mandates fight the model's judgement on mixed tasks; scope the mandate to the outputs it was written for"),
        (r"rispondi sempre (in|con)\b", "rigid format mandate (IT)",
         "limitare il mandato agli output per cui è nato"),
    ],
}

# Pairs of directive phrases that cannot both hold: both present in one
# text = one contradiction finding naming the pair.
CONTRADICTION_PAIRS = [
    (r"\bbe (very )?concise\b", r"\bbe (fully )?exhaustive\b",
     "concise vs exhaustive"),
    (r"\balways explain", r"\bnever explain", "always vs never explain"),
    (r"\bsii (molto )?conciso\b", r"\bsii esaustivo\b", "conciso vs esaustivo (IT)"),
    (r"\banswer immediately\b", r"\bthink (as long|for as long) as you (need|want)\b",
     "answer-immediately vs think-unbounded"),
]

_ADVICE_DEFAULT = "stale-pattern hit: justify it for the CURRENT model or remove it"


def _texts_of(doc):
    if not isinstance(doc, dict):
        return {}
    texts = doc.get("texts")
    if isinstance(texts, dict):
        return {str(k): str(v or "") for k, v in texts.items()}
    if doc.get("text") is not None:
        return {"text": str(doc.get("text") or "")}
    return {}


def _merged_patterns(doc):
    merged = {cat: list(rows) for cat, rows in PATTERNS.items()}
    extra = doc.get("patterns") if isinstance(doc, dict) else None
    if isinstance(extra, dict):
        for cat, rows in extra.items():
            if isinstance(rows, list):
                for rx in rows:
                    merged.setdefault(str(cat), []).append(
                        (str(rx), "operator-supplied pattern", _ADVICE_DEFAULT))
    disabled = doc.get("disabled") if isinstance(doc, dict) else None
    if isinstance(disabled, list):
        for cat in disabled:
            merged.pop(str(cat), None)
    return merged


def _find_line(text, match_start):
    return text.count("\n", 0, match_start) + 1


def audit(doc):
    """Scan prompt/rule texts for stale anti-patterns. Pure, report-only."""
    findings = []
    try:
        texts = _texts_of(doc)
        patterns = _merged_patterns(doc if isinstance(doc, dict) else {})
        for name, text in texts.items():
            low = text.lower()
            for cat, rows in patterns.items():
                for rx, label, advice in rows:
                    try:
                        m = re.search(rx, low)
                    except re.error:
                        continue
                    if m:
                        findings.append({
                            "text": name, "category": cat, "pattern": label,
                            "line": _find_line(low, m.start()),
                            "excerpt": text[max(0, m.start() - 40):
                                            m.end() + 40].strip(),
                            "advice": advice})
            for rx_a, rx_b, label in CONTRADICTION_PAIRS:
                try:
                    if re.search(rx_a, low) and re.search(rx_b, low):
                        findings.append({
                            "text": name, "category": "contradiction",
                            "pattern": label, "line": 0, "excerpt": "",
                            "advice": "two directives in one text cannot both "
                                      "hold; keep the one the current model "
                                      "should follow and delete the other"})
                except re.error:
                    continue
    except Exception:  # noqa: BLE001 — an audit must never take the caller down
        return {"format": FORMAT, "findings": findings,
                "counts": {}, "verdict": "findings" if findings else "clean"}
    counts = {}
    for f in findings:
        counts[f["category"]] = counts.get(f["category"], 0) + 1
    return {"format": FORMAT, "findings": findings, "counts": counts,
            "verdict": "findings" if findings else "clean"}
