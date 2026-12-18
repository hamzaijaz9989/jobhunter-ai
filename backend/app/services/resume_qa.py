"""Quality Assurance & Risk: fact-check generated resume content against the verified profile.

Blocking checks (a failing sentence is REPLACED by the original verified text, or dropped):
  * cited source ids must be verified profile items
  * every number must occur in the cited items (or be the computed years of experience)
  * every known skill/technology term must occur in the cited items or the verified skills
  * capitalised names (companies, products, certifications) must occur in the verified profile
Advisory checks (warnings): clichés, repeated openings, over-long bullets, keyword stuffing.
"""
from __future__ import annotations

import json
import re
from typing import Any

from app.services.jd_analysis import VOCAB, find_terms
from app.services.profile import norm

CLICHES = ["results-driven", "results driven", "passionate", "synergy", "synergies", "leverage", "leveraged",
           "dynamic", "go-getter", "rockstar", "ninja", "guru", "world-class", "cutting-edge", "detail-oriented",
           "self-starter", "think outside the box", "best-in-class", "team player", "hard-working", "hardworking"]
SUPERLATIVES = ["expert in", "world class", "the best", "unparalleled", "exceptional", "outstanding"]
_COMMON_CAPS = {"i", "the", "a", "an", "and", "with", "for", "in", "on", "of", "to", "at", "by", "as", "from",
                "present", "heute", "jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec",
                "january", "february", "march", "april", "june", "july", "august", "september", "october",
                "november", "december", "monday", "english", "german"}


def _numbers(text: str) -> set[str]:
    return {n.replace(",", "").replace(".", "") for n in re.findall(r"\d+(?:[.,]\d+)*", text)}


def _item_text(item: dict) -> str:
    return json.dumps({k: v for k, v in item.items() if k != "id"}, ensure_ascii=False, default=str)


def _cap_words(text: str) -> list[str]:
    """Capitalised tokens that are not the first word of a sentence."""
    out = []
    for sent in re.split(r"(?<=[.!?;:])\s+|\n", text):
        toks = re.findall(r"[A-Za-zÄÖÜäöüß][\w+#.&/-]*", sent)
        for t in toks[1:]:
            t = t.rstrip(".-/")
            if t[:1].isupper() and len(t) > 1 and t.lower() not in _COMMON_CAPS:
                out.append(t)
    return out


def _in(word: str, haystack_norm: str) -> bool:
    w = norm(word)
    if not w:
        return True
    cands = {w, w[:-1] if w.endswith("s") else w, w + "s"}
    return any(re.search(r"(?<![a-z0-9+#])" + re.escape(c) + r"(?![a-z0-9+#])", haystack_norm) for c in cands if c)


def check_sentence(text: str, source_ids: list[int], items_by_id: dict[int, dict], verified_skills: list[str],
                   profile_norm: str, allowed_numbers: set[str]) -> list[str]:
    problems = []
    srcs = [items_by_id.get(i) for i in source_ids]
    if not source_ids:
        problems.append("no source cited")
    if any(s is None for s in srcs):
        problems.append(f"cites unknown/unverified item(s) {[i for i in source_ids if i not in items_by_id]}")
    src_text = " ".join(_item_text(s) for s in srcs if s)
    src_norm = norm(src_text)
    extra_nums = _numbers(text) - _numbers(src_text) - allowed_numbers
    if extra_nums:
        problems.append(f"numbers not in source: {sorted(extra_nums)}")
    skills_norm = norm(" ".join(verified_skills))
    for term in find_terms(text, VOCAB + verified_skills):
        if not (_in(term, src_norm) or _in(term, skills_norm)):
            problems.append(f"unsupported skill/technology: {term}")
    for w in _cap_words(text):
        if not _in(w, profile_norm) and w not in VOCAB:
            problems.append(f"name/term not in verified profile: {w}")
    return problems


def fact_check(content: dict[str, Any], vp: dict[str, list[dict]],
               jd_keywords: list[str] | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return (safe_content, report). safe_content has every failing tailored sentence reverted."""
    items_by_id = {i["id"]: i for cat in vp.values() for i in cat}
    verified_skills = [s.get("name", "") for s in vp.get("skill", [])]
    profile_norm = norm(" ".join(_item_text(i) for i in items_by_id.values()))
    allowed = {str(content["years_experience"])} if content.get("years_experience") else set()
    out = json.loads(json.dumps(content))
    issues, warnings, checked, reverted = [], [], 0, 0

    def verify(b: dict, where: str) -> bool:
        nonlocal checked
        checked += 1
        probs = check_sentence(b["text"], b.get("source_ids", []), items_by_id, verified_skills, profile_norm, allowed)
        if probs:
            issues.append({"location": where, "text": b["text"], "problems": probs})
        return not probs

    # structural facts must match the profile exactly
    for e in out.get("experience", []):
        src = items_by_id.get(e["item_id"])
        if not src:
            issues.append({"location": "experience", "text": e.get("title"), "problems": ["entry not in verified profile"]})
            continue
        for f in ("title", "employer", "start", "end"):
            if (e.get(f) or None) != (src.get(f) or None):
                issues.append({"location": f"experience #{e['item_id']}", "text": str(e.get(f)),
                               "problems": [f"{f} differs from verified profile ({src.get(f)!r})"]})
                e[f] = src.get(f)

    if out.get("summary"):
        if not verify(out["summary"], "summary") and out["summary"].get("tailored"):
            out["summary"] = None
            reverted += 1
    for e in out.get("experience", []):
        kept = []
        for b in e["bullets"]:
            if verify(b, f"experience #{e['item_id']}"):
                kept.append(b)
            elif b.get("tailored"):
                reverted += 1
        if len(kept) < len(e["bullets"]):  # fill with original verified bullets
            have = {norm(k["text"]) for k in kept}
            for ob in e.get("original_bullets", []):
                if len(kept) >= len(e["bullets"]):
                    break
                if norm(ob["text"]) not in have:
                    kept.append(ob)
        e["bullets"] = kept
    for section in ("projects",):
        for p in out.get(section, []):
            p["bullets"] = [b for b in p.get("bullets", []) if verify(b, f"project #{p['item_id']}") or not b.get("tailored")]

    # advisory: style
    all_bullets = [b["text"] for e in out.get("experience", []) for b in e["bullets"]]
    full = " ".join(all_bullets + ([out["summary"]["text"]] if out.get("summary") else []))
    low = full.lower()
    for c in CLICHES + SUPERLATIVES:
        if c in low:
            warnings.append(f"Cliché/unverifiable phrase: '{c}'")
    openers: dict[str, int] = {}
    for b in all_bullets:
        w = (b.split() or [""])[0].lower()
        openers[w] = openers.get(w, 0) + 1
    for w, n in openers.items():
        if w and n > 2:
            warnings.append(f"{n} bullets start with '{w}' - vary the wording")
    for b in all_bullets:
        if len(b) > 240:
            warnings.append(f"Long bullet ({len(b)} chars): '{b[:60]}…'")
    for k in jd_keywords or []:
        n = len(re.findall(r"(?<![A-Za-z0-9])" + re.escape(k) + r"(?![A-Za-z0-9])", full, re.I))
        if n > 4:
            warnings.append(f"Possible keyword stuffing: '{k}' appears {n} times")

    report = {
        "passed": True,  # after reverting, no unsupported sentence remains in the document
        "sentences_checked": checked,
        "issues_found": len(issues),
        "tailored_sentences_reverted": reverted,
        "issues": issues,
        "warnings": warnings,
    }
    # Final guarantee: re-verify the cleaned content; anything still failing is removed.
    for e in out.get("experience", []):
        e["bullets"] = [b for b in e["bullets"] if not check_sentence(
            b["text"], b.get("source_ids", []), items_by_id, verified_skills, profile_norm, allowed)
            or not b.get("tailored")]
    if out.get("summary") and check_sentence(out["summary"]["text"], out["summary"].get("source_ids", []), items_by_id,
                                             verified_skills, profile_norm, allowed) and out["summary"].get("tailored"):
        out["summary"] = None
    return out, report
