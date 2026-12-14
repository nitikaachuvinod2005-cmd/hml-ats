"""Reads the experience and degree requirements out of a job description, with plain rules (no AI call).
The HR form stays the source of truth: these values only pre-fill it."""
import re

_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
          "ten": 10, "twelve": 12, "fifteen": 15, "twenty": 20}
_NUM = r"(\d{1,2}(?:\.\d)?|" + "|".join(_WORDS) + r")"
_YRS = r"(?:years?|yrs?)"
# "5 years", "5+ years", "3-5 years", "3 to 5 years", "five (5) years"
_RANGE = re.compile(rf"\b{_NUM}\s*(?:\(\s*\d+\s*\)\s*)?(?:\+|\s*(?:-|–|—|to)\s*{_NUM})?\s*\+?\s*{_YRS}\b", re.I)
_EXP = re.compile(r"experience|exp\b|worked|working|background|track record|handling|managing", re.I)
_SOFT = re.compile(r"\b(prefer(?:red)?|desirable|desired|advantage|added advantage|nice to have|a plus|bonus)\b", re.I)


def _n(s: str) -> float:
    s = s.lower()
    return float(_WORDS[s]) if s in _WORDS else float(s)


def _sentences(text: str) -> list[str]:
    return [p.strip() for p in re.split(r"(?<=[.;!?])\s+|\n+|•|·|•", text) if p.strip()]


def min_years(text: str) -> float | None:
    """First 'N years' in a sentence about experience; for a range (3-5 years) the lower end."""
    found: list[float] = []
    for sent in _sentences(text):
        if not _EXP.search(sent) or re.search(r"\b(age|aged|old|established|since|founded|incorporated)\b", sent, re.I):
            continue
        for m in _RANGE.finditer(sent):
            v = _n(m.group(1))
            if 0 < v <= 40:
                found.append(v)
                break
        if found and not _SOFT.search(sent):
            return found[-1]
    return found[0] if found else None


_SPECIFIC = {
    "doctorate": re.compile(r"\b(ph\.?\s?d|doctorate|doctoral)\b", re.I),
    "master": re.compile(r"\b(master'?s?|post[\s-]?graduate|m\.?\s?sc|m\.?\s?tech|m\.?\s?com|mba|pgdm|m\.?\s?phil)\b", re.I),
    "bachelor": re.compile(r"\b(bachelor'?s?|b\.?\s?sc|b\.?\s?tech|b\.?\s?com|bba|bca|b\.?\s?e)\b", re.I),
    "diploma": re.compile(r"\b(diploma|polytechnic)\b", re.I),
}
_GENERIC = re.compile(r"\b(degree|graduate|graduation|under[\s-]?graduate)\b", re.I)
_RANK = {"diploma": 1, "bachelor": 2, "master": 3, "doctorate": 4}
_EDU_CTX = re.compile(r"\b(degree|qualification|education|educational|graduate|graduation|diploma|bachelor|master|ph\.?\s?d|doctorate|mba|b\.?\s?sc|b\.?\s?tech|m\.?\s?sc|m\.?\s?tech|b\.?\s?com|m\.?\s?com)", re.I)
_PREF = re.compile(r"\b(preferred|preferably|desirable|desired|added advantage|advantage|a plus|nice to have)\b", re.I)


def education(text: str) -> str | None:
    """The lowest level named as required ('Bachelor's or Master's' means bachelor). Anything after
    the part of a sentence that says 'preferred' or 'desirable' is ignored.
    A bare 'degree' or 'graduate' means bachelor."""
    required: list[str] = []
    for sent in _sentences(text):
        if not _EDU_CTX.search(sent):
            continue
        head = " ".join(seg for seg in re.split(r"[,;]|\bbut\b", sent) if not _PREF.search(seg))   # drop 'X preferred'
        levels = [lv for lv, pat in _SPECIFIC.items() if pat.search(head)]
        if not levels and _GENERIC.search(head):
            levels = ["bachelor"]
        if levels:
            required.append(min(levels, key=_RANK.get))
    return min(required, key=_RANK.get) if required else None
