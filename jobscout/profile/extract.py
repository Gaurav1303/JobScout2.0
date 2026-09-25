"""Resume text -> Profile: by the LLM, or by simple heuristics in keyword-only mode.

Either way the user reviews and edits the result; the heuristics only need
to give them a head start (name, skills section, years from job dates).
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import date

from langchain_core.messages import HumanMessage, SystemMessage

from ..llm import LLM, BudgetExceeded, LLMUnavailable, StructuredOutputError
from .schema import Profile

logger = logging.getLogger(__name__)

ROLE = "resume_extractor"
PROMPT_VERSION = "profile-v1"
MAX_RESUME_CHARS = 24_000

SYSTEM_PROMPT = """You read a resume and fill in a candidate profile that will drive a job search.
Use only what the resume says; never invent employers, skills or places.
- target_roles: 2-5 job titles this person would most plausibly apply for next, judging by their recent roles. Plain titles without seniority words (no "Senior", "Lead", "II").
- years_experience: total professional experience in years. Count overlapping jobs once; leave out internships and study. If it isn't stated, work it out from the job dates (today is {today}).
- seniority: their current level, from their latest title and years.
- skills: concrete skills, tools and domains, most important first.
- locations: where they live or say they want to work (city and/or country).
- work_modes: only if the resume states a preference for remote, hybrid or onsite work.
- summary: two sentences on what they do best, written to help judge whether a job fits."""


@dataclass
class Extraction:
    profile: Profile
    #: "llm" or "heuristic".
    method: str
    #: Why the LLM wasn't used, when it was configured but failed.
    warning: str = ""


def extract_profile(text: str, llm: LLM | None) -> Extraction:
    if llm is None or not llm.configured(ROLE):
        return Extraction(heuristic_profile(text), "heuristic")
    resume = text[:MAX_RESUME_CHARS]
    messages = [
        SystemMessage(SYSTEM_PROMPT.format(today=date.today().isoformat())),
        HumanMessage(f"Resume:\n\n{resume}"),
    ]
    try:
        profile = llm.structured(ROLE, Profile, messages, prompt_version=PROMPT_VERSION, cache_input=resume)
    except (LLMUnavailable, StructuredOutputError, BudgetExceeded) as exc:
        return Extraction(heuristic_profile(text), "heuristic", f"LLM extraction failed ({exc}); used simple heuristics")
    except Exception as exc:  # noqa: BLE001 - a provider outage must not block onboarding
        logger.exception("resume extraction failed")
        return Extraction(heuristic_profile(text), "heuristic", f"LLM extraction failed ({type(exc).__name__}: {exc})")
    return Extraction(profile, "llm")


# --------------------------------------------------------------------------- #
# Heuristics (keyword-only mode)
# --------------------------------------------------------------------------- #

_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"


def _point(i: int) -> str:
    """A date like "Jul 2024", "07/2024" or "2024", with numbered groups."""
    return rf"(?:(?P<m{i}>{_MONTH})\s+|(?P<n{i}>\d{{1,2}})\s*/\s*)?(?P<y{i}>(?:19|20)\d\d)"


_RANGE = re.compile(
    _point(1) + r"\s*(?:-|–|—|to|until)\s*" + r"(?:(?P<now>present|current|now|today|ongoing)|" + _point(2) + ")",
    re.I,
)
_STATED_YEARS = re.compile(r"(\d{1,2}(?:\.\d)?)\s*\+?\s*(?:years|yrs)\b(?:\s+of)?(?:\s+\w+){0,4}?\s+experience", re.I)
_HEADER = re.compile(r"^\W*([A-Za-z][A-Za-z &/]{2,40}?)\s*:?\s*$")
_EXPERIENCE_HEADERS = ("experience", "work experience", "professional experience", "employment", "work history", "career history")
_SKILL_HEADERS = ("skills", "technical skills", "core skills", "key skills", "skills & tools", "tools", "competencies", "core competencies")
_STOP_HEADERS = ("education", "certifications", "projects", "publications", "awards", "languages", "interests", "references", "volunteering")
_MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
_NOT_WORK = re.compile(r"\b(?:intern|internship|trainee|apprentice|b\.?sc|m\.?sc|b\.?tech|degree|university|college)\b", re.I)
_SENIOR_WORDS = re.compile(r"\b(?:senior|sr\.?|junior|jr\.?|lead|principal|staff|head of|chief|intern|trainee|ii|iii|iv)\b", re.I)


def heuristic_profile(text: str, *, today: date | None = None) -> Profile:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    sections = _sections(lines)
    name, name_at = _name(lines)
    headline = _headline(lines, name_at + 1)
    years = _stated_years(text)
    if years is None:
        years = _years_from_dates(sections.get("experience") or lines, today or date.today())
    roles = [_SENIOR_WORDS.sub("", headline).strip(" ,-|/")] if headline else []
    return Profile(
        name=name,
        headline=headline,
        target_roles=[r for r in roles if r],
        years_experience=years,
        seniority=_seniority(headline, years),
        skills=_skills(sections.get("skills", []), lines),
    )


def _sections(lines: list[str]) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {}
    current: str | None = None
    for line in lines:
        header = _HEADER.match(line)
        label = header.group(1).lower().strip() if header else ""
        if label in _EXPERIENCE_HEADERS:
            current = "experience"
            continue
        if label in _SKILL_HEADERS:
            current = "skills"
            continue
        if label in _STOP_HEADERS or (header and label.split()[0] in _STOP_HEADERS):
            current = None
            continue
        if current:
            sections.setdefault(current, []).append(line)
    return sections


def _name(lines: list[str]) -> tuple[str, int]:
    """The name line near the top ("Maria Gonzalez, RN, BSN" -> "Maria Gonzalez") and its index."""
    for index, line in enumerate(lines[:3]):
        candidate = line.split(",")[0].split("|")[0].strip()
        words = candidate.split()
        if 2 <= len(words) <= 4 and all(w[:1].isupper() and w.replace("-", "").replace("'", "").replace(".", "").isalpha() for w in words):
            return candidate, index
    return "", -1


def _headline(lines: list[str], start: int) -> str:
    for line in lines[start : start + 2]:
        if "@" in line or re.search(r"\d{3}", line) or len(line) > 70:
            continue
        return line.split("|")[0].strip()
    return ""


def _stated_years(text: str) -> float | None:
    values = [float(m.group(1)) for m in _STATED_YEARS.finditer(text[:3000])]
    values = [v for v in values if v <= 50]
    return max(values) if values else None


def _month_index(match: re.Match, month: str, number: str, year: str, default: int) -> int:
    if match.group(month):
        m = _MONTHS.get(match.group(month)[:3].lower(), default)
    elif match.group(number):
        m = min(max(int(match.group(number)), 1), 12)
    else:
        m = default
    return int(match.group(year)) * 12 + m - 1


def _years_from_dates(lines: list[str], today: date) -> float | None:
    spans: list[tuple[int, int]] = []
    now = today.year * 12 + today.month - 1
    for index, line in enumerate(lines):
        context = line + " " + (lines[index - 1] if index else "")
        if _NOT_WORK.search(context):
            continue
        for m in _RANGE.finditer(line):
            start = _month_index(m, "m1", "n1", "y1", 1)
            end = now if m.group("now") else _month_index(m, "m2", "n2", "y2", 12)
            if start <= end <= now + 1:
                spans.append((start, end))
    if not spans:
        return None
    spans.sort()
    months, (cur_start, cur_end) = 0, spans[0]
    for start, end in spans[1:]:
        if start <= cur_end:
            cur_end = max(cur_end, end)
        else:
            months += cur_end - cur_start + 1
            cur_start, cur_end = start, end
    months += cur_end - cur_start + 1
    return round(months / 12, 1)


def _skills(section: list[str], lines: list[str]) -> list[str]:
    source = section or [line.split(":", 1)[1] for line in lines if re.match(r"^\s*(?:technical\s+)?skills\s*:", line, re.I)]
    skills: list[str] = []
    for line in source:
        if ":" in line and len(line.split(":", 1)[0]) < 30:
            line = line.split(":", 1)[1]
        skills.extend(part.strip(" •·-*") for part in re.split(r"[,;|•·]", line))
    return [s for s in skills if 1 < len(s) <= 40][:25]


def _seniority(headline: str, years: float | None) -> str | None:
    title = headline.lower()
    for word, level in (("intern", "intern"), ("director", "director"), ("head of", "director"), ("manager", "manager"),
                        ("lead", "lead"), ("principal", "lead"), ("staff", "lead"), ("senior", "senior"), ("sr", "senior"),
                        ("junior", "associate"), ("associate", "associate")):
        if re.search(rf"\b{word}\b", title):
            return level
    if years is None:
        return None
    return "associate" if years < 2 else "mid" if years < 5 else "senior"
