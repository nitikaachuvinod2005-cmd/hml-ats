"""Scoring and ranking. This is plain code, so the same resume always gets the same score and every
point can be explained. Gemini supplies facts and one 0-10 fit rating; it never sets the final score.

Key guard: a skill only counts if the resume line quoted as evidence really appears in the resume
text AND that line mentions the skill. Invented skills earn nothing."""
from __future__ import annotations

import math

from .schemas import (
    EDU_RANK, CandidateExtract, CandidateResult, Component, JobRequirements, Reason, SkillEvidence,
)
from .skills import DEFAULT, SkillDictionary

MIN_EVIDENCE_CHARS = 6
GAP_FLAG_MONTHS = 12
DEFAULT_TARGET_YEARS = 5.0
BASE_CREDIT = 0.75        # share of a skill's points earned just by having it
SKILL_SCALE_YEARS = 3.0   # depth curve: about 63% at 3 years of use, 86% at 6, 96% at 10


def _squash(s: str) -> str:
    return " ".join(s.split()).lower()


def evidence_ok(ev: SkillEvidence, text_squashed: str, sk: SkillDictionary) -> bool:
    quote = _squash(ev.evidence).strip(" -•*·")
    if len(quote) < MIN_EVIDENCE_CHARS or len(quote) > 400:
        return False
    if quote not in text_squashed:
        return False
    return sk.line_mentions(ev.evidence, ev.skill)


def _short(s: str, n: int = 170) -> str:
    s = " ".join(s.split())
    return s if len(s) <= n else s[: n - 1] + "…"


def score_candidate(
    job: JobRequirements,
    ex: CandidateExtract | None,
    text: str,
    display_name: str,
    *,
    readable: bool = True,
    extra_flags: list[str] | None = None,
    sk: SkillDictionary = DEFAULT,
) -> CandidateResult:
    cid = ex.candidate_id if ex else ""
    flags = list(extra_flags or [])
    if not readable or ex is None:
        return CandidateResult(
            candidate_id=cid, display_name=display_name, score=0, readable=False,
            flags=flags or ["Could not read this resume: review it manually"],
            missing_must=list(job.must_have),
        )

    w = job.weights
    squashed = _squash(text)
    verified: dict[str, SkillEvidence] = {}
    unverified: set[str] = set()
    for ev in ex.skills:
        c = sk.canon(ev.skill)
        if evidence_ok(ev, squashed, sk):
            if c not in verified or (ev.years or 0) > (verified[c].years or 0):
                verified[c] = ev
        else:
            unverified.add(c)

    components: list[Component] = []
    reasons: list[Reason] = []

    def depth(n: str) -> float:
        """0..1: how deep the experience with a verified skill is. Unknown years count as middling."""
        yrs_ = verified[sk.canon(n)].years
        return 0.5 if yrs_ is None else 1 - math.exp(-yrs_ / SKILL_SCALE_YEARS)

    def skill_part(names: list[str], weight: float, label: str):
        matched, missing = [], []
        for n in names:
            (matched if sk.canon(n) in verified else missing).append(n)
        # finding a skill earns 75% of its share; the last 25% grows smoothly with years of use
        credit = sum(BASE_CREDIT + (1 - BASE_CREDIT) * depth(n) for n in matched)
        pts = round(weight * credit / len(names), 2) if names else 0.0
        components.append(Component(
            name=label, points=pts, max_points=round(weight, 2) if names else 0.0,
            detail=f"{len(matched)} of {len(names)} found" if names else "none listed"))
        return matched, missing

    must_m, must_x = skill_part(job.must_have, w.must_have, "Must-have skills")
    nice_m, _ = skill_part(job.nice_to_have, w.nice_to_have, "Nice-to-have skills")

    for n in must_m:
        ev = verified[sk.canon(n)]
        yrs = f" ({ev.years:g} yrs)" if ev.years else ""
        reasons.append(Reason(text=f"Must-have skill: {n}{yrs}", evidence=_short(ev.evidence)))
    for n in nice_m:
        reasons.append(Reason(text=f"Nice-to-have skill: {n}", evidence=_short(verified[sk.canon(n)].evidence)))

    # experience
    yrs = ex.total_years_experience
    target = job.min_years if job.min_years > 0 else DEFAULT_TARGET_YEARS
    # meeting the wanted years earns 60% of the points; years beyond that keep adding, with no hard ceiling
    y = yrs or 0
    exp_frac = (0.6 * min(y / target, 1.0) + 0.4 * (1 - math.exp(-max(y - target, 0) / target))) if yrs is not None else 0.0
    components.append(Component(
        name="Experience", points=round(w.experience * exp_frac, 2), max_points=round(w.experience, 2),
        detail=(f"{yrs:g} yrs vs {target:g} wanted" if yrs is not None else "not stated")))
    if yrs is not None:
        need = f" (role wants {job.min_years:g}+)" if job.min_years else ""
        reasons.append(Reason(text=f"{yrs:g} years of experience{need}"))
    else:
        flags.append("Years of experience not stated")

    # education
    level = EDU_RANK.get(ex.highest_education or "none", 0)
    if job.education_level:
        required = EDU_RANK[job.education_level]
        edu_frac = 1.0 if required == 0 else min(level / required, 1.0)
        edu_detail = f"{ex.highest_education or 'not stated'} vs {job.education_level} wanted"
    else:
        edu_frac = 1.0 if level >= 1 else 0.5
        edu_detail = ex.highest_education or "not stated"
    components.append(Component(
        name="Education", points=round(w.education * edu_frac, 2), max_points=round(w.education, 2),
        detail=edu_detail))
    if ex.highest_education and ex.highest_education != "none":
        reasons.append(Reason(text=f"Education: {ex.highest_education}"))

    # AI fit rating
    if ex.fit_rating is None:
        fit_frac, fit_detail = 0.5, "no rating, neutral"
        flags.append("No overall fit rating")
    else:
        fit_frac, fit_detail = ex.fit_rating / 10, f"{ex.fit_rating}/10"
    components.append(Component(
        name="Overall fit (AI view)", points=round(w.fit * fit_frac, 2), max_points=round(w.fit, 2),
        detail=fit_detail))
    if ex.fit_reason:
        reasons.append(Reason(text=f"Overall fit: {_short(ex.fit_reason, 220)}"))

    # flags
    if must_x:
        flags.append("Missing must-have: " + ", ".join(must_x))
    claimed_unverified = sorted(unverified)
    if claimed_unverified:
        flags.append(f"{len(claimed_unverified)} claimed skill(s) had no supporting line and were ignored")
    if ex.employment_gap_months and ex.employment_gap_months > GAP_FLAG_MONTHS:
        flags.append(f"Employment gap of about {ex.employment_gap_months} months")

    total = round(sum(c.points for c in components), 1)
    return CandidateResult(
        candidate_id=cid, display_name=display_name, score=total, components=components,
        reasons=reasons, matched_must=must_m, missing_must=must_x, matched_nice=nice_m,
        flags=flags, readable=True, below_requirements=bool(must_x),
    )


def rank_and_shortlist(results: list[CandidateResult], job: JobRequirements) -> list[CandidateResult]:
    """Sort best first, number the ranks, mark the top N as shortlisted. Readable resumes always
    rank above unreadable ones. Ties: more must-haves matched, then more years, then id."""
    def years_of(r: CandidateResult) -> float:
        for c in r.components:
            if c.name == "Experience":
                return c.points
        return 0.0

    ordered = sorted(
        results,
        key=lambda r: (not r.readable, -r.score, -len(r.matched_must), -years_of(r), r.candidate_id),
    )
    for i, r in enumerate(ordered, 1):
        r.rank = i
        r.shortlisted = r.readable and i <= job.shortlist_n
    _flag_cutoff_ties(ordered, job.shortlist_n)
    return ordered


def _flag_cutoff_ties(ordered: list[CandidateResult], n: int) -> None:
    """If candidates share the score at the shortlist cutoff, say so on each of them, so HR knows
    the cut between them was a tie-break and can look at them by hand."""
    readable = [r for r in ordered if r.readable]
    if len(readable) <= n or n < 1:
        return
    edge = round(readable[n - 1].score, 1)
    tied = [r for r in readable if round(r.score, 1) == edge]
    if len(tied) > 1 and any(not r.shortlisted for r in tied):
        msg = (f"Tied at the cutoff: {len(tied)} candidates scored {edge:g}. Order decided by must-haves matched, "
               "then experience, then upload order")
        for r in tied:
            r.flags.append(msg)
