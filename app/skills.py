"""Skills dictionary with synonyms, and word-boundary matching.

HR can add skills at run time (SkillDictionary.add). A skill that is not in the dictionary
still works: it matches itself."""
from __future__ import annotations

import re

SEED: dict[str, list[str]] = {
    "python": ["python", "python3"],
    "sql": ["sql", "mysql", "postgresql", "postgres", "t-sql", "pl/sql", "sql server"],
    "excel": ["excel", "ms excel", "microsoft excel", "advanced excel", "spreadsheets"],
    "power bi": ["power bi", "powerbi", "power-bi"],
    "tableau": ["tableau"],
    "statistics": ["statistics", "statistical analysis", "statistical modelling", "statistical modeling"],
    "machine learning": ["machine learning", "ml", "scikit-learn", "sklearn", "xgboost"],
    "data analysis": ["data analysis", "data analytics", "analytics"],
    "data visualization": ["data visualization", "data visualisation", "dashboards", "dashboarding"],
    "java": ["java"],
    "javascript": ["javascript", "js", "node.js", "nodejs"],
    "typescript": ["typescript"],
    "react": ["react", "react.js", "reactjs"],
    "c++": ["c++"],
    "c#": ["c#"],
    ".net": [".net", "dotnet", "asp.net"],
    "r": ["r"],
    "aws": ["aws", "amazon web services"],
    "azure": ["azure", "microsoft azure"],
    "docker": ["docker", "containers"],
    "git": ["git", "github", "gitlab"],
    "etl": ["etl", "data pipelines", "data pipeline"],
    "communication": ["communication", "communication skills", "stakeholder management"],
    "leadership": ["leadership", "team lead", "led a team", "managed a team"],
    "project management": ["project management", "pmp", "agile", "scrum"],
    "recruitment": ["recruitment", "talent acquisition", "hiring", "sourcing"],
    "payroll": ["payroll"],
    "hr analytics": ["hr analytics", "people analytics", "workforce analytics"],
    "employee engagement": ["employee engagement", "engagement surveys"],
    "compliance": ["compliance", "labour law", "labor law", "statutory compliance"],
}

_CASE_SENSITIVE_MAX_LEN = 1  # single letters like "R" or "C" must match with the same case


def _norm(s: str) -> str:
    return " ".join(s.lower().split())


def _build_pattern(alias: str) -> re.Pattern:
    esc = re.escape(alias.strip())
    esc = esc.replace(r"\ ", r"[\s\-]+")
    flags = 0 if len(alias.strip()) <= _CASE_SENSITIVE_MAX_LEN else re.IGNORECASE
    return re.compile(rf"(?<![A-Za-z0-9+#]){esc}(?![A-Za-z0-9+#])", flags)


class SkillDictionary:
    def __init__(self, seed: dict[str, list[str]] | None = None):
        self._canon_of: dict[str, str] = {}
        self._aliases: dict[str, list[str]] = {}
        self._patterns: dict[str, list[re.Pattern]] = {}
        for canon, aliases in (seed or SEED).items():
            self.add(canon, aliases)

    def add(self, canon: str, aliases: list[str] | None = None) -> None:
        c = _norm(canon)
        forms = {c, *(_norm(a) for a in (aliases or []))}
        self._aliases[c] = sorted(forms)
        for f in forms:
            self._canon_of[f] = c
        self._patterns[c] = [_build_pattern(f if len(f) > 1 else f.upper()) for f in sorted(forms)]

    def canon(self, skill: str) -> str:
        n = _norm(skill)
        if n in self._canon_of:
            return self._canon_of[n]
        if n not in self._aliases:          # unknown skill: it is its own canonical form
            self.add(n)
        return n

    def known_skills(self) -> list[str]:
        return sorted(self._aliases)

    def line_mentions(self, line: str, skill: str) -> bool:
        c = self.canon(skill)
        return any(p.search(line) for p in self._patterns[c])

    def find_line(self, text: str, skill: str) -> str | None:
        """First line of the text that mentions the skill (used as evidence)."""
        for line in text.splitlines():
            if line.strip() and self.line_mentions(line, skill):
                return line.strip()
        return None


DEFAULT = SkillDictionary()
