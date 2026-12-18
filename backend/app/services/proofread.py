"""Spelling / grammar check for generated documents (resumes, cover letters).

Report-only by design: a correction could change a verified fact (a name, a tool, a number), so
nothing is rewritten automatically. Findings are shown with the document; you fix the source fact
in your profile (or accept the wording) and regenerate.

Two layers:
- mechanical(): offline, deterministic checks (doubled words, spacing, capitalisation, brackets).
- ai_proofread(): optional model pass; every finding must quote text that really occurs in the
  document, otherwise it is discarded (no invented problems).
"""
from __future__ import annotations

import json
import re

_DOUBLED = re.compile(r"\b(\w{2,})\s+\1\b", re.I)
_SPACE_BEFORE_PUNCT = re.compile(r"\w\s+[,.;:!?](?:\s|$)")
_NO_SPACE_AFTER = re.compile(r"[a-z]{2,}[,;][A-Za-z]|[a-z]{3,}\.[A-Z][a-z]")
_LOWER_I = re.compile(r"(?:^|\s)i(?:\s|')")
# doubled words that are legitimate
_DOUBLE_OK = {"that", "had", "is", "bye", "very"}


def mechanical(text: str) -> list[str]:
    out: list[str] = []
    for m in _DOUBLED.finditer(text):
        if m.group(1).lower() not in _DOUBLE_OK:
            out.append(f"Repeated word: '{m.group(0)}'")
    if re.search(r"\S {2,}\S", text):
        out.append("Double space between words")
    for m in _SPACE_BEFORE_PUNCT.finditer(text):
        out.append(f"Space before punctuation: '{m.group(0).strip()}'")
    for m in _NO_SPACE_AFTER.finditer(text):
        out.append(f"Missing space after punctuation: '{m.group(0)}'")
    if _LOWER_I.search(" " + text):
        out.append("Lower-case 'i' used as a word")
    if text.count("(") != text.count(")"):
        out.append("Unbalanced brackets")
    for sent in re.split(r"(?<=[.!?])\s+", text):
        s = sent.strip()
        if len(s) > 1 and s[0].islower() and not re.match(r"^[a-z]+\.[a-z]", s):  # allow e.g. "e.g." / domains
            out.append(f"Sentence starts lower-case: '{s[:40]}'")
    seen: set[str] = set()
    return [x for x in out if not (x in seen or seen.add(x))][:20]


SYSTEM = ("You are a careful proofreader. Report ONLY real spelling, grammar and punctuation mistakes. "
          "Do not suggest style changes, do not rephrase, do not add or remove facts. "
          "Product names, company names, tool names and abbreviations are correct as written.")
PROMPT = """Language: {lang}
Text:
<<<
{text}
>>>
Return JSON only: {{"findings": [{{"original": "<exact words from the text, max 8 words>",
"suggestion": "<corrected words>", "reason": "<spelling|grammar|punctuation>: short explanation"}}]}}
Return {{"findings": []}} when there are no mistakes."""


def ai_proofread(text: str, lang: str = "en") -> tuple[list[str], str]:
    """Model proofreading; returns (findings, model). Raises LLMUnavailable / ValueError on failure."""
    from app.llm.router import complete

    res = complete("extraction", SYSTEM, PROMPT.format(lang=lang, text=text[:12000]), max_tokens=1500, expect_json=True)
    data = res.json()
    findings = data.get("findings", []) if isinstance(data, dict) else []
    out = []
    for f in findings[:15]:
        if not isinstance(f, dict):
            continue
        orig, sug = str(f.get("original", "")).strip(), str(f.get("suggestion", "")).strip()
        if not orig or not sug or orig == sug or orig not in text:  # must quote the real document
            continue
        out.append(f"Spelling/grammar: '{orig}' → '{sug}' ({str(f.get('reason', ''))[:80]})")
    return out, f"{res.provider}:{res.model}"


def check(text: str, lang: str = "en", use_ai: bool = True) -> dict:
    """Combined report: {"mechanical": [...], "ai": [...], "ai_model": str|None, "ai_error": str|None}."""
    rep: dict = {"mechanical": mechanical(text), "ai": [], "ai_model": None, "ai_error": None}
    if use_ai:
        try:
            rep["ai"], rep["ai_model"] = ai_proofread(text, lang)
        except Exception as e:  # unavailable model or unparsable reply: the offline checks still stand
            rep["ai_error"] = f"{type(e).__name__}: {str(e)[:160]}"
    return rep


def warnings(rep: dict) -> list[str]:
    w = list(rep["mechanical"]) + list(rep["ai"])
    if rep.get("ai_error"):
        w.append("AI proofreading unavailable - only offline checks ran.")
    return w


def dumps(rep: dict) -> str:
    return json.dumps(rep, ensure_ascii=False)
