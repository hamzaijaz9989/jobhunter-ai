"""Vacancy-level fraud indicators, found in the vacancy text itself (German and English).

Deterministic rules only, every finding quotes the text that triggered it. Severity:
* critical -> the vacancy is "high risk" whoever the company is (payment demands, money-mule work,
  early requests for ID or bank data, cheque cashing);
* major    -> "suspicious" (messenger-only contact, free-mail recruiter addresses, apply link on a
  domain unrelated to the company);
* minor    -> shown as a caution, does not lower the assessment on its own;
* info     -> context (e.g. posted by a recruitment agency), never a risk.
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit

FREEMAIL = {"gmail.com", "googlemail.com", "yahoo.com", "yahoo.de", "outlook.com", "outlook.de", "hotmail.com",
            "hotmail.de", "live.com", "live.de", "msn.com", "gmx.de", "gmx.net", "gmx.com", "web.de",
            "t-online.de", "icloud.com", "me.com", "aol.com", "aol.de", "proton.me", "protonmail.com",
            "mail.com", "mail.de", "freenet.de", "posteo.de", "yandex.com", "yandex.ru", "zoho.com"}

# Hosts that legitimately carry other companies' vacancies (job boards, ATS vendors).
JOB_PLATFORMS = ("arbeitsagentur.de", "linkedin.com", "indeed.com", "indeed.de", "rozee.pk", "mustakbil.com", "bayt.com", "remotive.com", "himalayas.app", "stepstone.de", "xing.com",
                 "wellfound.com", "angel.co", "arbeitnow.com", "adzuna.de", "adzuna.com", "greenhouse.io",
                 "lever.co", "ashbyhq.com", "smartrecruiters.com", "recruitee.com", "personio.de",
                 "personio.com", "join.com", "softgarden.io", "softgarden.de", "myworkdayjobs.com",
                 "workday.com", "successfactors.com", "successfactors.eu", "jobs.sap.com", "taleo.net",
                 "icims.com", "jobvite.com", "breezy.hr", "workable.com", "bamboohr.com", "dvinci-hr.com",
                 "d.vinci.de", "rexx-systems.com", "concludis.de", "umantis.com", "haufe.de", "onlyfy.jobs",
                 "prescreen.io", "jobs.ch", "karriere.at", "monster.de", "glassdoor.de", "glassdoor.com",
                 "kununu.com", "jobware.de", "heise.de", "get-in-it.de", "honeypot.io", "germantechjobs.de",
                 "berlinstartupjobs.com", "jobteaser.com", "talent.com", "jooble.org", "jobrapido.com",
                 "kimeta.de", "meinestadt.de", "stellenanzeigen.de", "jobboerse.de", "jobexport.de", "google.com", "bit.ly")

_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")

# (code, severity, title, explanation, patterns)
_RULES: list[tuple[str, str, str, str, list[str]]] = [
    ("payment_request", "critical", "Asks you to pay",
     "Legitimate employers never charge applicants (fees, deposits, training or starter kits).",
     [r"(you|applicants?|candidates?|bewerber(innen)?)\s+(must|need to|have to|are required to|will need to)\s+pay",
      r"\bpay (a|an|the) (small |one-time |refundable |one time )?(registration|application|processing|training|"
      r"onboarding|admin\w*|starter|equipment|visa|background[- ]check) (fee|deposit|kit|package)",
      r"(registration|application|processing|administration|admin) fee",
      r"(upfront|advance) (payment|fee)",
      r"(bewerbungs|bearbeitungs|vermittlungs|schulungs|anmelde|einschreibe|aufnahme)geb(ü|ue)hr",
      r"\bkaution\b", r"\bvorkasse\b", r"starter[- ]?(paket|kit)\b[^.\n]{0,40}(kaufen|bezahlen|erwerben|purchase|buy)",
      r"(zahlen|bezahlen|überweisen|ueberweisen|entrichten) (sie|du) (zunächst|zuerst|vorab|einmalig)"]),
    ("money_mule", "critical", "Money or parcel forwarding work",
     "Receiving and passing on money or parcels for others is a classic money-laundering / reshipping scam.",
     [r"finanz(agent|manager)", r"(zahlungen|gelder|geld|überweisungen|ueberweisungen) (weiterleiten|empfangen und)",
      r"(transfer|forward|process) (funds|payments|money) (to|for|on behalf)", r"receive (funds|payments) (into|on) your",
      r"(paket|waren)agent", r"pakete (an|entgegen)nehmen und (weiter|versenden)", r"(package|parcel) (forwarding|reshipping)",
      r"reshipping", r"(use|provide) your (own )?(private |personal )?bank account"]),
    ("cheque_scheme", "critical", "Cheque cashing / buying equipment with a sent cheque",
     "Fake-cheque scams ask new hires to cash a cheque and send part of the money on.",
     [r"(cash|deposit) (a|the) (check|cheque)", r"scheck (einlösen|einloesen|einreichen)",
      r"(check|cheque) (to|for) (buy|purchase) (your )?(equipment|laptop|office)"]),
    ("early_sensitive_data", "critical", "Requests ID or bank data up front",
     "Passport/ID copies, bank details or tax IDs are only needed after a signed contract, never to apply.",
     [r"(send|provide|upload|submit)[^.\n]{0,40}(copy of (your )?(passport|id card|identity card|driver'?s licen[cs]e)|bank (details|account)|social security|tax id)",
      r"(personalausweis|reisepass|ausweis)(kopie|[^.\n]{0,30}(kopie|zusenden|schicken|senden|hochladen))",
      r"kopie (ihres|deines|des|eures) (personalausweis|reisepass|ausweis|führerschein|fuehrerschein)",
      r"(senden|schicken|übermitteln|uebermitteln|hochladen)[^.\n]{0,40}(personalausweis|reisepass|ausweisdokument|bankverbindung|bankdaten|iban)",
      r"(bankverbindung|bankdaten|iban|kontodaten)[^.\n]{0,40}(zusenden|schicken|senden|angeben|mitteilen)",
      r"(steuer-?id|sozialversicherungsnummer)[^.\n]{0,40}(zusenden|schicken|senden|bewerbung)"]),
    ("crypto_payment", "critical", "Cryptocurrency handling for others",
     "Jobs that pay or move money through crypto wallets are a common fraud pattern.",
     [r"(bitcoin|btc|usdt|crypto(currency)?|krypto(währung|waehrung)?)\s*(wallet|transfer|payment|zahlung|überweisen|ueberweisen)",
      r"(pay|paid|bezahlt|vergütung|verguetung)[^.\n]{0,30}(in|via|per) (bitcoin|crypto|krypto|usdt)"]),
    ("messenger_contact", "major", "Contact only via WhatsApp / Telegram / Signal",
     "Recruiting exclusively through messengers hides the sender's identity; verify on the official website.",
     [r"(contact|message|text|apply|write|reach)[^.\n]{0,30}(on|via|through|per|by) (whatsapp|telegram|signal|wechat)",
      r"(whatsapp|telegram|signal)[^.\n]{0,25}(bewerben|melden|kontaktieren|schreiben|nachricht|contact|apply)",
      r"(bewerbung|kontakt|melde dich|schreib uns)[^.\n]{0,30}(per|über|ueber|via) (whatsapp|telegram|signal)"]),
    ("too_good_pay", "minor", "Unusually easy money promised",
     "High pay for little work or experience is a typical lure. Fine for some roles; check the company.",
     [r"(earn|verdienen?( sie)?) (up to |bis zu )?[€$]?\s?\d[\d.,]*\s?(€|eur|euro|\$)?\s*(per|pro|a|am|/)\s*(day|tag|week|woche|hour|stunde)",
      r"(guaranteed|garantiertes?) (income|einkommen|verdienst)", r"passive[sn]? (income|einkommen)",
      r"schnelle[sn]? geld", r"(easy|quick|fast) money", r"no experience (needed|required)[^.\n]{0,40}(earn|€|\$)"]),
    ("urgency_pressure", "minor", "Pressure to act immediately",
     "Artificial urgency is used to stop people from checking a company.",
     [r"(only|nur) (today|heute)", r"(respond|reply|antworte|melde dich) (within|innerhalb) (24|48) (hours|stunden)",
      r"(sofort|immediately) (geld|paid|bezahlt|cash)"]),
    ("agency_posting", "info", "Posted by a recruitment agency",
     "The real employer is not named. Normal for agencies; ask them who the client is before sharing documents.",
     [r"(im auftrag|für) (unseres|unserer) (kunden|mandanten|klienten)", r"on behalf of (our|a) client",
      r"personal(vermittlung|dienstleist|beratung)", r"(our client|unser kunde),? (a|ein|eine)",
      r"arbeitnehmerüberlassung|arbeitnehmerueberlassung"]),
]
# "we cover your training fees", "keine Vermittlungsgebühr" -> not a payment demand
_NEGATED = re.compile(r"\b(we (cover|pay|reimburse|refund|take care of)|paid by (us|the company)|covered by|"
                      r"no (registration |application )?fees?|free of charge|übernehmen wir|wir übernehmen|"
                      r"wir zahlen|wir erstatten|kostenlos|kostenfrei|keine|keinerlei|ohne|provisionsfrei)\b", re.I)
_COMPILED = [(c, s, t, e, [re.compile(p, re.I) for p in ps]) for c, s, t, e, ps in _RULES]


def _clause(text: str, m: re.Match) -> str:
    """The sentence part around a match (negations only count inside the same sentence)."""
    start = max(text.rfind(ch, 0, m.start()) for ch in ".!?;\n") + 1
    return text[max(start, m.start() - 70):m.end()]


def _snippet(text: str, m: re.Match) -> str:
    a, b = max(0, m.start() - 50), min(len(text), m.end() + 50)
    return ("…" if a else "") + " ".join(text[a:b].split()) + ("…" if b < len(text) else "")


def registrable_domain(host_or_url: str | None) -> str | None:
    """'https://jobs.eu.example.co.uk/x' -> 'example.co.uk' (good enough for the TLDs we meet)."""
    if not host_or_url:
        return None
    h = urlsplit(host_or_url).netloc if "//" in host_or_url else host_or_url
    h = h.lower().split("@")[-1].split(":")[0].strip(".").removeprefix("www.")
    parts = h.split(".")
    if len(parts) < 2:
        return None
    if len(parts) >= 3 and parts[-2] in ("co", "com", "org", "net", "ac", "gov") and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def is_job_platform(domain: str | None) -> bool:
    return bool(domain) and any(domain == p or domain.endswith("." + p) for p in JOB_PLATFORMS)


def emails_in(text: str) -> list[str]:
    return sorted({m.group(0).lower() for m in _EMAIL.finditer(text or "")})


def scan_vacancy(title: str, description: str, company: str | None = None,
                 apply_url: str | None = None, company_domain: str | None = None) -> list[dict[str, Any]]:
    """Return findings [{code, severity, title, detail, evidence}] for one vacancy."""
    text = f"{title or ''}\n{description or ''}"
    flags: list[dict[str, Any]] = []
    for code, sev, ttl, expl, pats in _COMPILED:
        for p in pats:
            m = next((m for m in p.finditer(text)
                      if not (code == "payment_request" and _NEGATED.search(_clause(text, m)))), None)
            if m:
                flags.append({"code": code, "severity": sev, "title": ttl, "detail": expl, "evidence": _snippet(text, m)})
                break
    mails = emails_in(text)
    free = [e for e in mails if e.split("@")[1] in FREEMAIL]
    if free:
        flags.append({"code": "freemail_contact", "severity": "major", "title": "Recruiter uses a free-mail address",
                      "detail": "Companies recruit from their own domain. A Gmail/GMX/Outlook address is a common "
                                "impersonation sign - confirm the contact on the official website.",
                      "evidence": ", ".join(free[:3])})
    if company_domain:
        other = [e for e in mails if e not in free and registrable_domain(e) != company_domain
                 and not is_job_platform(registrable_domain(e))]
        if other:
            flags.append({"code": "email_domain_mismatch", "severity": "major",
                          "title": "Contact e-mail is not on the company's domain",
                          "detail": f"The company's website is {company_domain}; this vacancy asks you to write to "
                                    "another domain. Could be a parent company or agency - check before sending documents.",
                          "evidence": ", ".join(other[:3])})
        ad = registrable_domain(apply_url)
        if ad and ad != company_domain and not is_job_platform(ad):
            flags.append({"code": "apply_domain_mismatch", "severity": "major",
                          "title": "Application link leads to an unrelated website",
                          "detail": f"Applications go to {ad}, which is neither {company_domain} nor a known job "
                                    "platform. Open the company's own careers page instead.",
                          "evidence": apply_url})
    if not (company or "").strip() or (company or "").strip().lower() in ("(unknown company)", "confidential",
                                                                          "vertraulich", "anonym", "n/a"):
        flags.append({"code": "anonymous_employer", "severity": "minor", "title": "Employer not named",
                      "detail": "Without a company name nothing can be verified.", "evidence": company or ""})
    desc = (description or "").strip()
    if desc and len(desc) < 250:
        flags.append({"code": "vague_description", "severity": "minor", "title": "Very short vacancy text",
                      "detail": "Almost no information about tasks or requirements.", "evidence": f"{len(desc)} characters"})
    return flags


SEVERITY_RANK = {"critical": 3, "major": 2, "minor": 1, "info": 0}
