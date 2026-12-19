"""Recruiter post opportunities (brief §14) — from content YOU provide.

You paste a recruiter's or HR person's post ("We're hiring a React developer — send your CV to …").
JobHunter never logs in to LinkedIn or reads it automatically (its terms forbid that).

analyse() is deterministic and only reports what is literally in the text: hiring phrases, role titles,
company candidates, e-mail addresses, links, locations. Nothing is guessed silently: a company inferred
from an e-mail domain is labelled as such, and you confirm company and title before the post becomes a
vacancy. From there the normal flow applies: company research, tailored resume, cover letter,
application e-mail to the address in the post, sent only after your approval.
"""
from __future__ import annotations

import re
from typing import Any

from app.services.vacancy_risk import emails_in

HIRING = re.compile(r"(?i)\b(we(?:'re| are) hiring|now hiring|#hiring|hiring\b|looking for|we need|seeking|"
                    r"open (?:position|role)s?|job opening|vacanc(?:y|ies)|join (?:our|the) team|"
                    r"(?:send|share|drop|email) (?:your |me your |us your )?(?:cv|resume|résumé)|apply (?:via|through|by) e-?mail|"
                    r"interested candidates)\b")
SEEKER = re.compile(r"(?i)\b(open to work|i am looking for (?:a )?(?:new )?(?:job|role|opportunit)|#opentowork|"
                    r"seeking (?:new )?(?:opportunities|a job)|i'?m (?:actively )?looking for)\b")
_ROLE_WORD = r"[A-Z][\w+#./&-]*"
TITLE_PATTERNS = [
    re.compile(r"(?im)^\s*(?:position|role|job title|title|designation|opening)\s*[:\-–—−]\s*(.{3,80}?)\s*$"),
    re.compile(r"(?i)(?:we(?:'re| are) hiring|now hiring|#hiring|hiring|looking for|we need|seeking)\s*(?:an?\s+|for\s+(?:an?\s+)?)?[:\-–—−]?\s*"
               r"((?:(?:Senior|Junior|Sr\.?|Jr\.?|Lead|Mid-level|Associate|Principal|Head of)\s+)?" + _ROLE_WORD +
               r"(?:[ \t]+(?:of|and|&|/|-|" + _ROLE_WORD + r")){0,6})"),
]
ROLE_HINT = re.compile(r"(?i)(developer|engineer|manager|executive|representative|associate|specialist|analyst|"
                       r"designer|consultant|officer|coordinator|lead|intern|assistant|administrator|architect|"
                       r"writer|marketer|sdr|bdr|agent|accountant|recruiter|head of)")
COMPANY_PATTERNS = [
    re.compile(r"(?im)^\s*(?:company|organi[sz]ation|employer|client)\s*[:\-–—−]\s*(.{2,80}?)\s*$"),
    re.compile(r"(?:\bat|\bjoin|@)[ \t]+((?:[A-Z][\w&'-]*|[A-Z]{2,})(?:[ \t]+(?:[A-Z][\w&'-]*|[A-Z]{2,}|&)){0,3})"),
]
CITIES = ["Lahore", "Karachi", "Islamabad", "Rawalpindi", "Faisalabad", "Multan", "Peshawar", "Quetta", "Sialkot",
          "Gujranwala", "Hyderabad", "Dubai", "Riyadh", "Doha", "Berlin", "Munich", "Hamburg", "London"]
FREEMAIL = {"gmail.com", "yahoo.com", "hotmail.com", "outlook.com", "live.com", "icloud.com", "proton.me", "protonmail.com"}
# phone numbers written in the post (Pakistan 03xx / +92, or any +country number); 10-15 digits
PHONE = re.compile(r"(?<![\w+])(\+\d[\d \-()]{8,17}\d|0\d{2,3}[ \-]?\d{3}[ \-]?\d{4,5})(?![\w])")
# "Name • 3rd+" / "Name · 2nd": the author line of a LinkedIn post (from a screen capture)
POSTER = re.compile(r"(?m)^\s*([A-Z][^\n•·]{1,58}?)\s*[•·.]\s*(?:1st|2nd|3rd\+?)\b")
_STOP_COMPANY = {"We", "Our", "The", "This", "Us", "Linkedin", "LinkedIn", "Please", "Apply", "DM", "CV", "Remote"}


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip(" .,:;!-–|#").strip()


def analyse(text: str, post_url: str | None = None) -> dict[str, Any]:
    text = (text or "").strip()
    signals = sorted({m.group(0).lower() for m in HIRING.finditer(text)})
    seeker = bool(SEEKER.search(text))
    titles: list[str] = []
    for rx in ([] if seeker else TITLE_PATTERNS):
        for m in rx.finditer(text):
            t = _clean(m.group(1))
            t = re.split(r"(?i)\s+(?:to join|who|with|for our|in our|at|in|based|remote|on-?site|\(|–|—|-\s)", t)[0].strip()
            if 3 <= len(t) <= 80 and ROLE_HINT.search(t) and t not in titles:
                titles.append(t)
    companies: list[dict[str, str]] = []
    for rx in COMPANY_PATTERNS:
        for m in rx.finditer(text):
            c = _clean(m.group(1))
            if c and c.split()[0] not in _STOP_COMPANY and not ROLE_HINT.fullmatch(c) and \
                    c.lower() not in {x["name"].lower() for x in companies}:
                companies.append({"name": c, "from": "post text"})
    emails = [e for e in emails_in(text) if not re.match(r"^(no-?reply|donotreply)@", e)]
    for e in emails:
        dom = e.split("@")[1]
        if dom not in FREEMAIL:
            label = dom.split(".")[0]
            if not any(x["name"].lower().replace(" ", "").startswith(label.lower()) for x in companies):
                companies.append({"name": label.replace("-", " ").title(), "from": f"e-mail domain {dom} (check it)"})
    links = sorted(set(re.findall(r"https?://[^\s)>\]\"']+", text)))
    phones = []
    for m in PHONE.finditer(text):
        digits = re.sub(r"\D", "", m.group(1))
        if 10 <= len(digits) <= 15 and m.group(1).strip() not in phones:
            phones.append(m.group(1).strip())
    pm = POSTER.search(text)
    poster = _clean(pm.group(1)) if pm else None
    locs = [c for c in CITIES if re.search(rf"\b{c}\b", text)]
    if re.search(r"(?i)\bremote\b|work from home|\bwfh\b", text):
        locs.append("Remote")
    if re.search(r"(?i)\bhybrid\b", text):
        locs.append("Hybrid")
    missing = []
    if not titles:
        missing.append("job title")
    if not companies:
        missing.append("company")
    if not emails and not links and not phones:
        missing.append("how to apply (no e-mail address or link in the post)")
    warnings = []
    if seeker:
        warnings.append("This looks like a job seeker's post, not a vacancy.")
    if any(e.split("@")[1] in FREEMAIL for e in emails):
        warnings.append("The application address is a free-mail account (e.g. Gmail). That is common for small "
                        "recruiters, but check the person and company before sending your CV.")
    if phones and not emails:
        warnings.append("This post asks you to apply by phone or WhatsApp. JobHunter prepares your CV and cover "
                        "letter, but it never calls or messages anyone: contact them yourself.")
    if len(text) < 80:
        warnings.append("Very short text - paste the whole post including the details.")
    return {"is_hiring": bool(signals) and not (seeker and len(signals) < 2), "signals": signals, "titles": titles[:5],
            "companies": companies[:5], "emails": emails, "links": links[:10], "phones": phones[:3],
            "poster": poster, "locations": locs,
            "missing": missing, "warnings": warnings, "post_url": post_url}


def vacancy_text(text: str, post_url: str | None, poster: str | None) -> str:
    head = "Recruiter post" + (f" by {poster}" if poster else "") + (f" ({post_url})" if post_url else "") + ":"
    return f"{head}\n\n{text.strip()}"
