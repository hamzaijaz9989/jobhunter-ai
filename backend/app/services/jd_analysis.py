"""Job-description analysis: requirements, skills, keywords, language, seniority.

LLM (reasoning tier) when available; otherwise a deterministic analysis using a
skills vocabulary + the candidate's own verified skill names. The heuristic path is
transparent (method="heuristic") and never invents requirements: every keyword it
returns literally occurs in the job description.
"""
from __future__ import annotations

import re
from functools import lru_cache
from typing import Any

from app.services.profile import norm

# Compact multi-domain vocabulary (extend freely). Matching is case-insensitive,
# on word boundaries; items are canonical display forms.
VOCAB = [
    # languages
    "Python", "JavaScript", "TypeScript", "Java", "Kotlin", "Swift", "C", "C++", "C#", "Go", "Golang", "Rust",
    "Ruby", "PHP", "Scala", "R", "MATLAB", "SQL", "Bash", "PowerShell", "Dart", "Elixir", "Perl",
    # web / frameworks
    "React", "React.js", "Next.js", "Vue", "Vue.js", "Angular", "Svelte", "Node.js", "Express", "NestJS", "Django",
    "Flask", "FastAPI", "Spring", "Spring Boot", ".NET", "ASP.NET", "Rails", "Laravel", "HTML", "CSS", "Sass",
    "Tailwind", "Redux", "GraphQL", "REST", "REST APIs", "gRPC", "WebSockets", "jQuery", "Bootstrap", "Vite", "Webpack",
    "React Native", "Flutter", "Electron",
    # data / ML
    "PostgreSQL", "MySQL", "SQLite", "MongoDB", "Redis", "Elasticsearch", "Cassandra", "DynamoDB", "Snowflake",
    "BigQuery", "Spark", "Hadoop", "Kafka", "Airflow", "dbt", "Pandas", "NumPy", "scikit-learn", "TensorFlow",
    "PyTorch", "Keras", "LLM", "LLMs", "NLP", "Machine Learning", "Deep Learning", "Computer Vision", "Data Science",
    "Data Engineering", "ETL", "Power BI", "Tableau", "Excel", "Looker", "Statistics", "RAG", "LangChain",
    "Generative AI", "Prompt Engineering", "OpenAI", "Hugging Face",
    # cloud / devops
    "AWS", "Azure", "GCP", "Google Cloud", "Docker", "Kubernetes", "Terraform", "Ansible", "Jenkins", "GitHub Actions",
    "GitLab CI", "CI/CD", "Linux", "Nginx", "Microservices", "Serverless", "Helm", "Prometheus", "Grafana", "DevOps",
    "Git", "Playwright", "Selenium", "Cypress", "Jest", "pytest", "Unit Testing", "TDD", "n8n", "Zapier",
    # practices / domains
    "Agile", "Scrum", "Kanban", "Jira", "Confluence", "System Design", "Software Architecture", "Domain-Driven Design",
    "OOP", "Design Patterns", "Security", "OAuth", "SAP", "Salesforce", "SEO", "UX", "UI", "Figma", "Product Management",
    "Project Management", "Stakeholder Management", "Automation", "API Design", "Cloud", "Embedded", "IoT",
    # soft skills
    "Communication", "Teamwork", "Leadership", "Problem Solving", "Mentoring", "Ownership", "Collaboration",
    # languages (spoken)
    "English", "German", "Deutsch", "Englisch", "French", "Spanish", "Urdu", "Arabic",
]

_REQ_HEAD = re.compile(r"(requirements|qualifications|what you bring|your profile|must[- ]have|you have|"
                       r"dein profil|ihr profil|anforderungen|das bringst du mit|was du mitbringst|voraussetzungen)", re.I)
_PREF_HEAD = re.compile(r"(nice to have|preferred|bonus|plus|wünschenswert|von vorteil|idealerweise)", re.I)
_RESP_HEAD = re.compile(r"(responsibilities|what you.ll do|your tasks|deine aufgaben|ihre aufgaben|tasks|aufgaben)", re.I)

_DE_WORDS = {"und", "der", "die", "das", "mit", "für", "wir", "sie", "du", "ihre", "deine", "eine", "bei", "von", "auf"}
_EN_WORDS = {"and", "the", "with", "for", "we", "you", "your", "our", "a", "of", "to", "in", "will", "are"}


def detect_language(text: str) -> str:
    words = re.findall(r"[a-zäöüß]+", text.lower())
    de = sum(w in _DE_WORDS for w in words)
    en = sum(w in _EN_WORDS for w in words)
    return "de" if de > en else "en"


@lru_cache(maxsize=4096)
def _term_regex(term: str) -> re.Pattern:
    return re.compile(r"(?<![A-Za-z0-9+#.])" + re.escape(term) + r"(?![A-Za-z0-9+#])", re.I)


def find_terms(text: str, terms: list[str]) -> list[str]:
    """Terms (canonical form) that literally occur in text."""
    found, seen = [], set()
    low = text.lower()
    for t in terms:
        if len(t) == 1 and t not in ("C", "R"):
            continue
        if len(t) > 1 and t.lower() not in low:  # cheap pre-check: the boundary regex below can only match then
            continue
        if len(t) == 1:  # single letters only as a clear token, e.g. "C," or " R "
            if not re.search(r"(?<![\w.+#-])" + re.escape(t) + r"(?=[\s,;/)]|$)(?!\+|#)", text):
                continue
        elif not _term_regex(t).search(text):
            continue
        k = norm(t)
        if k not in seen:
            seen.add(k)
            found.append(t)
    return found


def _sections(text: str) -> dict[str, str]:
    """Split JD into requirement / preferred / responsibility blocks by headings."""
    out = {"required": "", "preferred": "", "responsibilities": "", "other": ""}
    cur = "other"
    for line in text.splitlines():
        s = line.strip()
        if 0 < len(s) < 60 and not s.startswith(("-", "•", "*")):
            if _PREF_HEAD.search(s):
                cur = "preferred"
                continue
            if _REQ_HEAD.search(s):
                cur = "required"
                continue
            if _RESP_HEAD.search(s):
                cur = "responsibilities"
                continue
        out[cur] += line + "\n"
    return out


def seniority(text: str, title: str) -> str:
    t = f"{title} {text}".lower()
    if re.search(r"\b(principal|staff|head of|director|lead)\b", t):
        return "lead"
    if re.search(r"\b(senior|sr\.?)\b", t):
        return "senior"
    if re.search(r"\b(junior|jr\.?|entry|graduate|werkstudent|intern|praktikum|trainee)\b", t):
        return "junior"
    return "mid"


def years_required(text: str) -> int | None:
    m = re.findall(r"(\d{1,2})\s*\+?\s*(?:years|yrs|jahre)", text, re.I)
    return min(int(x) for x in m) if m else None


def heuristic_analysis(title: str, description: str, extra_terms: list[str]) -> dict[str, Any]:
    secs = _sections(description)
    vocab = list(dict.fromkeys(extra_terms + VOCAB))
    all_terms = find_terms(description + "\n" + title, vocab)
    req_text = secs["required"] or secs["other"]
    required = find_terms(req_text, vocab)
    preferred = [t for t in find_terms(secs["preferred"], vocab) if norm(t) not in {norm(r) for r in required}]
    if not secs["required"]:  # no clear structure: everything found is treated as required
        required = [t for t in all_terms if norm(t) not in {norm(p) for p in preferred}]
    resp = [ln.strip(" -•*\t") for ln in secs["responsibilities"].splitlines() if len(ln.strip()) > 15][:12]
    return {
        "method": "heuristic",
        "language": detect_language(description),
        "seniority": seniority(description, title),
        "years_required": years_required(description),
        "required_skills": required,
        "preferred_skills": preferred,
        "keywords": all_terms,
        "responsibilities": resp,
        "qualifications": [ln.strip(" -•*\t") for ln in secs["required"].splitlines() if len(ln.strip()) > 10][:15],
    }


LLM_SYSTEM = """You analyse a job description for a resume-tailoring system.
Return ONLY JSON. Every skill/keyword you list must appear in the job description text (same wording).
Do not add requirements that are not written."""
LLM_PROMPT = """Return JSON:
{{"language": "en|de", "seniority": "junior|mid|senior|lead", "years_required": int|null,
 "required_skills": [], "preferred_skills": [], "keywords": [], "responsibilities": [], "qualifications": []}}

JOB TITLE: {title}
JOB DESCRIPTION:
<<<
{text}
>>>"""


def analyze(title: str, description: str, profile_terms: list[str]) -> dict[str, Any]:
    from app.llm.router import LLMUnavailable, complete

    base = heuristic_analysis(title, description, profile_terms)
    try:
        res = complete("reasoning", LLM_SYSTEM, LLM_PROMPT.format(title=title, text=description[:30000]),
                       max_tokens=3000, allow_local=False, expect_json=True)
        data = res.json()
    except (LLMUnavailable, ValueError):
        return base
    # keep only grounded terms (must literally occur in the JD)
    grounded = lambda xs: [x for x in xs if isinstance(x, str) and _term_regex(x).search(description + " " + title)]  # noqa: E731
    out = {
        "method": f"{res.provider}:{res.model}",
        "language": data.get("language") if data.get("language") in ("en", "de") else base["language"],
        "seniority": data.get("seniority") or base["seniority"],
        "years_required": data.get("years_required") if isinstance(data.get("years_required"), int) else base["years_required"],
        "required_skills": list(dict.fromkeys(grounded(data.get("required_skills", [])) + base["required_skills"])),
        "preferred_skills": grounded(data.get("preferred_skills", [])) or base["preferred_skills"],
        "keywords": list(dict.fromkeys(grounded(data.get("keywords", [])) + base["keywords"])),
        "responsibilities": [str(x) for x in data.get("responsibilities", [])][:15] or base["responsibilities"],
        "qualifications": [str(x) for x in data.get("qualifications", [])][:15] or base["qualifications"],
    }
    return out
