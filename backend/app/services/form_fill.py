"""Plan how to fill an employer's application form. Pure functions, no browser.

Values come only from: verified profile facts, your saved answers, the generated resume / cover letter,
or what you type in the approval screen. Anything else stays empty and is shown as "needs you".
Consent / privacy / terms / declaration checkboxes are never ticked automatically: each one must be
confirmed by you in the approval screen.
"""
from __future__ import annotations

import hashlib
import json
import re


# canonical field keys -> label/name patterns (EN + DE). Order matters (first match wins).
PATTERNS: list[tuple[str, re.Pattern]] = [(k, re.compile(p, re.I)) for k, p in [
    ("first_name", r"first.?name|given.?name|vorname|\bfname\b|firstname|forename"),
    ("last_name", r"last.?name|surname|family.?name|nachname|\blname\b|lastname"),
    ("full_name", r"^\s*(your\s+)?(full\s+)?name\s*\*?$|full.?name|vollst.ndiger name|vor- und nachname|\bname\b"),
    ("email", r"e-?mail"),
    ("phone", r"phone|telefon|mobil|handy|\btel\b|tel\.|rufnummer"),
    ("linkedin", r"linked.?in"),
    ("github", r"github"),
    ("website", r"website|portfolio|homepage|personal (site|url)|webseite"),
    ("city", r"^\s*(city|ort|stadt|wohnort|location|standort|current location|aktueller wohnort)\b"),
    ("resume_file", r"\b(cv|resume|résumé|lebenslauf|curriculum)\b"),
    ("cover_letter", r"cover.?letter|anschreiben|motivation|letter of motivation|message to (the )?hiring|begleitschreiben"),
]]
DECLARATION = re.compile(
    r"privacy|datenschutz|consent|einwillig|terms|\bagb\b|nutzungsbedingungen|declar|erkl.r|best.tig|certif|"
    r"i agree|ich stimme|zustimm|acknowledge|gdpr|dsgvo|accurate and complete|wahrheitsgem", re.I)
NOT_YOUR_NAME = re.compile(r"company|firma|unternehmen|school|schule|universit|hochschule|referen|manager|"
                           r"vorgesetzt|employer|arbeitgeber|user ?name|benutzer|file|datei|project|projekt", re.I)
NEVER_AUTO = re.compile(r"salary|gehalt|verg.tung|compensation|notice|k.ndigungsfrist|start date|eintritt|"
                        r"verf.gbar|available from|visa|work permit|arbeitserlaubnis|aufenthalt|sponsorship|"
                        r"gender|geschlecht|pronoun|disabilit|behinder|veteran|ethnic|religion|birth|geburt|age\b", re.I)


def field_text(f: dict) -> str:
    return " ".join(str(f.get(k) or "") for k in ("label", "name", "id", "placeholder", "autocomplete")).strip()


def classify(f: dict) -> str | None:
    kind, label = f.get("kind"), (f.get("label") or "")
    txt = field_text(f)
    ac = (f.get("autocomplete") or "").lower()
    if kind in ("checkbox", "radio") and DECLARATION.search(label or txt):
        return "declaration"
    ac_map = {"given-name": "first_name", "family-name": "last_name", "name": "full_name", "email": "email",
              "tel": "phone", "address-level2": "city", "url": "website"}
    if ac in ac_map:
        return ac_map[ac]
    if kind == "file":
        if re.search(r"cover|anschreiben|motivation", txt, re.I):
            return "cover_letter_file"
        if dict(PATTERNS)["resume_file"].search(txt) or not txt:
            return "resume_file"
        return None
    if kind == "email":
        return "email"
    if kind == "tel":
        return "phone"
    if NEVER_AUTO.search(label or txt):
        return None
    for key, pat in PATTERNS:
        if key == "resume_file":
            continue
        if pat.search(label) or pat.search(txt):
            if key == "cover_letter" and kind not in ("textarea", "text"):
                continue
            if key == "full_name" and NOT_YOUR_NAME.search(txt):
                return None
            return key
    return None


def profile_values(vp: dict) -> dict[str, tuple[str, str]]:
    """canonical key -> (value, source). Only verified personal facts."""
    out: dict[str, tuple[str, str]] = {}
    for p in vp.get("personal", []):
        fld, val = p.get("field"), str(p.get("value") or "").strip()
        if not val:
            continue
        src = f"profile:{p['id']}"
        if fld == "name":
            out["full_name"] = (val, src)
            parts = val.split()
            if len(parts) >= 2:
                out["first_name"], out["last_name"] = (" ".join(parts[:-1]), src), (parts[-1], src)
        elif fld in ("email", "phone", "linkedin", "github", "website"):
            out[fld] = (val, src)
        elif fld == "location":
            out["city"] = (val, src)
    return out


def match_saved(f: dict, answers: list[dict]) -> dict | None:
    txt = (f.get("label") or field_text(f)).lower()
    best = None
    for a in answers:
        kws = [k.lower().strip() for k in a.get("keywords", []) if k.strip()]
        hits = sum(1 for k in kws if k in txt)
        if hits and (best is None or hits > best[0]):
            best = (hits, a)
    return best[1] if best else None


def pick_option(value: str, options: list[dict]) -> str | None:
    v = value.strip().lower()
    for o in options:
        if v and v in (str(o.get("text", "")).strip().lower(), str(o.get("value", "")).strip().lower()):
            return str(o.get("value"))
    for o in options:
        t = str(o.get("text", "")).strip().lower()
        if v and t and (v in t or t in v) and len(t) > 1:
            return str(o.get("value"))
    return None


def plan(fields: list[dict], vp: dict, answers: list[dict], *, resume: dict | None, cover: dict | None,
         previous: list[dict] | None = None) -> list[dict]:
    """-> planned fields: field + {key, value, source, status}. Keeps your earlier answers for the same label."""
    pv = profile_values(vp)
    prev = {(p.get("label"), p.get("kind")): p for p in previous or [] if p.get("source") == "user"
            or p.get("status") == "declaration"}
    out = []
    for f in fields:
        if f.get("kind") in ("hidden", "submit", "button", "image", "reset", "password"):
            continue
        key = classify(f)
        p = {**f, "key": key, "value": None, "source": None, "status": "needs_user" if f.get("required") else "empty"}
        earlier = prev.get((f.get("label"), f.get("kind")))
        if key == "declaration":
            p.update(status="declaration", value=False, user_confirmed=False)
            if earlier and earlier.get("user_confirmed"):
                p.update(value=True, user_confirmed=True, source="user")
        elif earlier and earlier.get("source") == "user" and earlier.get("value") not in (None, ""):
            p.update(value=earlier["value"], source="user", status="filled")
        elif key in pv and f.get("kind") not in ("checkbox", "radio", "file"):
            val, src = pv[key]
            if f.get("kind") == "select":
                opt = pick_option(val, f.get("options") or [])
                if opt is not None:
                    p.update(value=opt, source=src, status="filled")
            else:
                p.update(value=val, source=src, status="filled")
        elif key == "resume_file" and resume:
            p.update(value=resume["path"], source=f"resume:{resume['id']}", status="filled")
        elif key == "cover_letter_file" and cover and cover.get("path"):
            p.update(value=cover["path"], source=f"cover_letter:{cover['id']}", status="filled")
        elif key == "cover_letter" and cover:
            p.update(value=cover["text"], source=f"cover_letter:{cover['id']}", status="filled")
        elif f.get("kind") not in ("file", "checkbox"):
            sa = match_saved(f, answers)
            if sa:
                val = sa["answer"]
                if f.get("kind") in ("select", "radio"):
                    val = pick_option(val, f.get("options") or [])
                if val is not None:
                    p.update(value=val, source=f"saved_answer:{sa['id']}", status="filled")
        if p["status"] == "empty" and f.get("kind") == "checkbox":
            p["status"] = "optional"  # e.g. talent pool / newsletter: left unticked unless you tick it
        out.append(p)
    return out


def readiness(planned: list[dict]) -> list[str]:
    """Problems that block approval. Empty = ready."""
    probs = []
    for p in planned:
        lbl = p.get("label") or p.get("name") or "unnamed field"
        if p["status"] == "declaration" and p.get("required") and not p.get("user_confirmed"):
            probs.append(f"Confirm or reject the declaration: “{lbl[:120]}”")
        elif p.get("required") and p["status"] != "declaration" and p.get("value") in (None, "", False):
            probs.append(f"Required field needs your answer: “{lbl[:120]}”")
    return probs


def fingerprint(fields: list[dict]) -> str:
    """Identifies the form's structure, so a changed form is never submitted with an old approval."""
    sig = sorted((re.sub(r"\s+", " ", str(f.get("label") or f.get("name") or "")).strip().lower(),
                  f.get("kind"), bool(f.get("required"))) for f in fields
                 if f.get("kind") not in ("hidden", "submit", "button", "image", "reset"))
    return hashlib.sha256(json.dumps(sig).encode()).hexdigest()


CONFIRM = re.compile(
    r"thank you for (your )?(applying|application|interest)|thanks for applying|application (has been |was )?"
    r"(received|submitted|sent)|we('| ha)ve received your|successfully (submitted|applied|sent)|"
    r"vielen dank f.r (ihre|deine) bewerbung|(ihre|deine) bewerbung (ist |wurde )?(bei uns )?"
    r"(eingegangen|erhalten|.bermittelt|versendet|verschickt)|erfolgreich (.bermittelt|versendet|gesendet|abgeschickt)|"
    r"danke f.r (ihre|deine) bewerbung", re.I)


def confirmation_in(text: str) -> str | None:
    m = CONFIRM.search(text or "")
    if not m:
        return None
    s = max(0, m.start() - 120)
    return " ".join(text[s:m.end() + 180].split())
