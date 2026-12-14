"""Data shapes. CandidateExtract is also the format Gemini must return, so it has NO name or
contact fields: the model never needs them and never receives them."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

EDU_RANK = {"none": 0, "diploma": 1, "bachelor": 2, "master": 3, "doctorate": 4}
EduLevel = Literal["none", "diploma", "bachelor", "master", "doctorate"]


class Weights(BaseModel):
    must_have: float = 40
    nice_to_have: float = 15
    experience: float = 20
    education: float = 10
    fit: float = 15

    @model_validator(mode="after")
    def _normalise_to_100(self):
        parts = ("must_have", "nice_to_have", "experience", "education", "fit")
        if any(getattr(self, p) < 0 for p in parts):
            raise ValueError("weights cannot be negative")
        total = sum(getattr(self, p) for p in parts)
        if total <= 0:
            raise ValueError("weights must add up to more than zero")
        if abs(total - 100) > 1e-9:
            for p in parts:
                setattr(self, p, getattr(self, p) * 100 / total)
        return self


class JobRequirements(BaseModel):
    title: str = "Untitled role"
    must_have: list[str] = Field(min_length=1)
    nice_to_have: list[str] = []
    min_years: float = Field(0, ge=0, le=50)
    education_level: EduLevel | None = None
    shortlist_n: int = Field(10, ge=1, le=100)
    weights: Weights = Weights()

    @field_validator("must_have", "nice_to_have")
    @classmethod
    def _clean(cls, v: list[str]) -> list[str]:
        seen, out = set(), []
        for s in v:
            s = " ".join(s.split())
            if s and s.lower() not in seen:
                seen.add(s.lower())
                out.append(s)
        return out


class SkillEvidence(BaseModel):
    skill: str
    years: float | None = Field(None, ge=0, le=60)
    evidence: str = Field(description="One line copied exactly from the resume")


class CandidateExtract(BaseModel):
    candidate_id: str
    skills: list[SkillEvidence] = []
    total_years_experience: float | None = Field(None, ge=0, le=60)
    highest_education: EduLevel | None = None
    recent_roles: list[str] = []
    employment_gap_months: int | None = Field(None, ge=0, le=600)
    fit_rating: int | None = Field(None, ge=0, le=10)
    fit_reason: str | None = None


class Component(BaseModel):
    name: str
    points: float
    max_points: float
    detail: str = ""


class Reason(BaseModel):
    text: str
    evidence: str | None = None


class CandidateResult(BaseModel):
    candidate_id: str
    display_name: str                      # for HR's screen only; never sent to Gemini
    score: float = 0
    components: list[Component] = []
    reasons: list[Reason] = []
    matched_must: list[str] = []
    missing_must: list[str] = []
    matched_nice: list[str] = []
    flags: list[str] = []
    readable: bool = True
    rank: int | None = None
    shortlisted: bool = False
    below_requirements: bool = False
    email: str | None = None               # read from the resume by code; HR screen only, never sent to Gemini
