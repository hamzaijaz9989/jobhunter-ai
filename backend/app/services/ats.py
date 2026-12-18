"""ATS readability check on the RENDERED files (what an applicant tracking system sees).

Parses the generated PDF (pypdf) and DOCX (python-docx) back to text and checks:
extractability, standard headings, contact details, structure (no tables/images/text
in headers), length, keyword coverage vs. the job description (split into
"you have it but it's missing" vs. "genuine gap"), and keyword stuffing.
The score is a readability/coverage heuristic, NOT an interview probability.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from app.services.jd_analysis import find_terms
from app.services.profile import norm


def pdf_text(path: Path) -> tuple[str, int]:
    from pypdf import PdfReader

    r = PdfReader(str(path))
    return "\n".join((p.extract_text() or "") for p in r.pages), len(r.pages)


def docx_info(path: Path) -> dict[str, Any]:
    import docx

    d = docx.Document(str(path))
    header_text = " ".join(p.text for s in d.sections for p in s.header.paragraphs + s.footer.paragraphs).strip()
    return {"text": "\n".join(p.text for p in d.paragraphs), "tables": len(d.tables),
            "images": len(d.inline_shapes), "header_footer_text": header_text}


def ats_check(pdf: Path, docx_path: Path, content: dict[str, Any], analysis: dict[str, Any] | None,
              verified_skill_names: list[str]) -> dict[str, Any]:
    text, pages = pdf_text(pdf)
    dinfo = docx_info(docx_path)
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, weight: int, detail: str) -> None:
        checks.append({"name": name, "ok": ok, "weight": weight, "detail": detail})

    add("Text extractable (PDF)", len(text.strip()) > 150, 20, f"{len(text)} characters extracted")
    add("Text extractable (DOCX)", len(dinfo["text"].strip()) > 150, 5, f"{len(dinfo['text'])} characters")
    heads = content["headings"]
    expected = [heads["experience"]] if content.get("experience") else []
    expected += [heads["education"]] if content.get("education") else []
    expected += [heads["skills"]] if content.get("skills") else []
    missing_heads = [h for h in expected if h.lower() not in text.lower()]
    add("Standard section headings", not missing_heads, 15,
        "all present" if not missing_heads else f"missing: {', '.join(missing_heads)}")
    hdr = content.get("header", {})
    contact_ok = all(v.lower() in text.lower() for k, v in hdr.items() if k in ("email", "phone"))
    add("Contact details in body text", contact_ok and bool(hdr.get("email")), 10,
        "email/phone readable" if contact_ok and hdr.get("email") else "email or phone missing/unreadable")
    add("Name present", bool(hdr.get("name")) and hdr.get("name", "").lower() in text.lower(), 5,
        hdr.get("name") or "no verified name in profile")
    add("No tables / images / header-footer text (DOCX)",
        dinfo["tables"] == 0 and dinfo["images"] == 0 and not dinfo["header_footer_text"], 10,
        f"tables={dinfo['tables']} images={dinfo['images']}")
    add("Length", pages <= 2, 5, f"{pages} page(s)")
    dates = re.findall(r"\b(?:[A-Z][a-z]{2} \d{4}|\d{2}/\d{4})\b", text)
    add("Consistent date format", len({("mon" if d[0].isalpha() else "num") for d in dates}) <= 1, 5,
        f"{len(dates)} dates found")

    cov: dict[str, Any] = {}
    if analysis:
        req = analysis.get("required_skills", [])
        pref = analysis.get("preferred_skills", [])
        present_req = find_terms(text, req)
        present_pref = find_terms(text, pref)
        have = {norm(s) for s in verified_skill_names}
        miss_req = [k for k in req if norm(k) not in {norm(p) for p in present_req}]
        cov = {
            "required_total": len(req), "required_present": present_req,
            "required_missing_but_in_profile": [k for k in miss_req if norm(k) in have],
            "required_missing_gaps": [k for k in miss_req if norm(k) not in have],
            "preferred_total": len(pref), "preferred_present": present_pref,
            "required_coverage_pct": round(100 * len(present_req) / len(req)) if req else None,
            "preferred_coverage_pct": round(100 * len(present_pref) / len(pref)) if pref else None,
        }
        pct = cov["required_coverage_pct"]
        add("Required-keyword coverage", pct is None or pct >= 60, 20,
            "no required keywords identified" if pct is None else f"{pct}% of required keywords present")
        stuffed = [k for k in req + pref
                   if len(re.findall(r"(?<![A-Za-z0-9])" + re.escape(k) + r"(?![A-Za-z0-9])", text, re.I)) > 5]
        add("No keyword stuffing", not stuffed, 5, "ok" if not stuffed else f"over-used: {', '.join(stuffed)}")

    total = sum(c["weight"] for c in checks)
    score = round(100 * sum(c["weight"] for c in checks if c["ok"]) / total) if total else 0
    return {"score": score, "pages": pages, "checks": checks, "coverage": cov,
            "note": "Readability/coverage heuristic - not a prediction of interview chances."}
