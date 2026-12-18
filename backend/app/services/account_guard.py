"""Account protection: JobHunter's own network traffic never reaches your job-marketplace accounts.

LinkedIn, Indeed and the other marketplaces forbid automated access and can restrict accounts that use it.
JobHunter therefore never contacts them itself, enforced here in ONE place rather than by convention:

* every HTTP client JobHunter uses for the web (job sources, company research) refuses these hosts, also after
  a redirect (an employer site that forwards to linkedin.com is not followed);
* the automated browser window aborts every request to them (pages, embedded "Apply with LinkedIn/Indeed"
  widgets, tracking pixels), so even a session stored in that window is never sent;
* sign-ins and "apply yourself" pages open in YOUR normal browser, which JobHunter cannot see or control.

What JobHunter still uses: job links in alert e-mails you received (only read from Gmail, never opened by
JobHunter) and text you paste.
"""
from __future__ import annotations

import re
from urllib.parse import urlsplit

# Always protected, whatever the marketplace settings say (incl. their CDNs and short-link / tracking hosts).
_FIXED = re.compile(
    r"(^|\.)(linkedin\.com|linkedin\.cn|licdn\.com|lnkd\.in|"
    r"indeed\.[a-z]{2,3}(\.[a-z]{2})?|indeedemail\.com|indeed-static\.com|indeedassessments\.com|"
    r"glassdoor\.[a-z.]+|xing\.com|stepstone\.[a-z.]+|wellfound\.com|angel\.co|"
    r"rozee\.pk|mustakbil\.com|bayt\.com)$", re.I)

# for Playwright routing (matches the URL, not just the host)
BROWSER_PATTERN = re.compile(
    r"^[a-z]+://([^/?#]*\.)?(linkedin\.com|linkedin\.cn|licdn\.com|lnkd\.in|indeed\.[a-z]{2,3}(\.[a-z]{2})?|"
    r"indeedemail\.com|indeed-static\.com|indeedassessments\.com)(:\d+)?([/?#]|$)", re.I)


class ProtectedHost(Exception):
    pass


def host_of(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""


def is_protected(url: str) -> bool:
    h = host_of(url)
    if not h:
        return False
    if _FIXED.search(h):
        return True
    from app.services.marketplaces import marketplace_for_url  # includes marketplaces you added
    return marketplace_for_url(url) is not None


def check(url: str) -> None:
    if is_protected(url):
        raise ProtectedHost(f"{host_of(url)} is a job marketplace: JobHunter never contacts it, to protect your account")


def httpx_hook(request) -> None:  # httpx event hook: runs for every request, redirects included
    check(str(request.url))
