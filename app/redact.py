"""Remove personal fields from resume text BEFORE anything is sent to Gemini.

This is rule-based and not perfect. It removes the common cases (email, phone, links, ID numbers,
address / date-of-birth / gender lines, and the candidate's name) and reports what it removed.
The name is returned separately so HR's own screen can show it; it never goes to the model."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
URL = re.compile(
    r"(?:https?://|www\.)\S+"
    r"|\b(?:[a-z]{2,3}\.)?(?:linkedin|github|gitlab|twitter|facebook|instagram|behance|medium)\.com/\S*",
    re.I,
)
AADHAAR = re.compile(r"(?<!\d)\d{4}[\s\-]\d{4}[\s\-]\d{4}(?!\d)")
PAN = re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")
PHONE_IN = re.compile(r"(?<![\d.])(?:\+?91[\s\-]?|0)?[6-9]\d{4}[\s\-]?\d{5}(?!\d)")
PHONE_INTL = re.compile(r"(?<![\d.])\+\d{1,3}[\s\-]?\d[\d\s\-]{7,13}\d(?!\d)")
PHONE_LANDLINE = re.compile(r"(?<![\d.])\(?0\d{2,4}\)?[\s\-]?\d{6,8}(?!\d)")
PERSONAL_LINE = re.compile(
    r"^\s*(?:name|full name|date of birth|dob|d\.o\.b\.?|born|gender|sex|marital status|nationality|"
    r"father'?s?\s*name|mother'?s?\s*name|spouse|religion|passport(?:\s*no\.?)?|"
    r"permanent address|current address|present address|residential address|address|residence|"
    r"languages known|hobbies)\b\s*[:\-–].*$",
    re.I | re.M,
)
HEADING_WORDS = {
    "resume", "curriculum", "vitae", "cv", "profile", "summary", "objective", "experience", "education",
    "skills", "contact", "career", "professional", "personal", "details", "projects", "certifications",
}
NAME_LINE = re.compile(r"^[A-Za-z][A-Za-z.'\-]+(?:\s+[A-Za-z][A-Za-z.'\-]+){1,3}$")

INJECTION = re.compile(
    r"ignore\s+(?:all\s+|any\s+|the\s+)?(?:previous|prior|above)\s+(?:instructions|rules)"
    r"|disregard\s+(?:the\s+)?(?:above|previous|instructions)"
    r"|you\s+are\s+(?:now\s+)?(?:an?\s+)?(?:ai|assistant|language model)"
    r"|(?:give|assign|rate)\s+(?:this\s+)?candidate\s+(?:a\s+)?(?:score|rating)\s+of\s+\d+"
    r"|system\s+prompt",
    re.I,
)


@dataclass
class Redacted:
    text: str
    display_name: str | None
    counts: dict[str, int] = field(default_factory=dict)


def find_name(text: str) -> str | None:
    """Guess the candidate's name from the first few non-empty lines."""
    seen = 0
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        seen += 1
        if seen > 3:
            break
        if not NAME_LINE.match(line):
            continue
        words = [w.lower().strip(".'-") for w in line.split()]
        if any(w in HEADING_WORDS for w in words):
            continue
        if all(w[:1].isupper() for w in line.split()):
            return line
    return None


def looks_like_injection(text: str) -> bool:
    return bool(INJECTION.search(text))


def redact(text: str, filename_hint: str | None = None) -> Redacted:
    counts: dict[str, int] = {}

    def sub(pattern: re.Pattern, token: str, key: str, s: str) -> str:
        s, n = pattern.subn(token, s)
        if n:
            counts[key] = counts.get(key, 0) + n
        return s

    name = find_name(text)
    out = text
    out = sub(PERSONAL_LINE, "[REMOVED]", "personal_lines", out)
    out = sub(EMAIL, "[EMAIL]", "email", out)
    out = sub(URL, "[LINK]", "link", out)
    out = sub(AADHAAR, "[ID]", "id_number", out)
    out = sub(PAN, "[ID]", "id_number", out)
    out = sub(PHONE_INTL, "[PHONE]", "phone", out)
    out = sub(PHONE_IN, "[PHONE]", "phone", out)
    out = sub(PHONE_LANDLINE, "[PHONE]", "phone", out)

    if name:
        pat = re.compile(r"\b" + r"\s+".join(re.escape(w) for w in name.split()) + r"\b", re.I)
        out, n = pat.subn("[NAME]", out)
        if n:
            counts["name"] = n
        # a name written in a different order or part (e.g. only the surname) is not caught: known limit
    return Redacted(text=out, display_name=name or filename_hint, counts=counts)


_BAD_EMAIL = re.compile(r"^(no-?reply|noreply|example|test|name|email|yourname|abc|xyz)@|\.(png|jpe?g|gif|svg|pdf|docx?)$", re.I)


def find_email(text: str) -> str | None:
    """The candidate's own email, read from the raw resume text. Kept only in the HR workspace, never
    sent to Gemini (redact() removes it from the text the model sees)."""
    text = re.sub(r"(?i)\bmailto:", " ", text)
    for m in EMAIL.finditer(text):
        e = m.group(0).strip(".-_").lower()
        if len(e) <= 120 and not _BAD_EMAIL.search(e):
            return e
    return None
