"""The candidate profile: what the resume says, as the user edited it."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

#: The generic seniority ladder (docs/BLUEPRINT.md section 7).
SENIORITY_LEVELS: tuple[str, ...] = ("intern", "associate", "mid", "senior", "lead", "manager", "director")
Seniority = Literal["intern", "associate", "mid", "senior", "lead", "manager", "director"]
WorkMode = Literal["remote", "hybrid", "onsite"]


class Profile(BaseModel):
    """Extracted from the resume by the LLM (or heuristics), then edited by the user."""

    model_config = ConfigDict(extra="ignore")

    name: str = Field("", description="The candidate's full name.")
    headline: str = Field("", description="One line: current or most recent role and focus, e.g. 'Backend engineer, payments'.")
    target_roles: list[str] = Field(
        default_factory=list,
        description="2-5 job titles this person would apply for next, most likely first, e.g. "
        "['Backend Engineer', 'Software Engineer']. Plain titles, no seniority words.",
    )
    years_experience: float | None = Field(
        None, description="Total years of professional (post-degree, non-internship) experience."
    )
    seniority: Seniority | None = Field(None, description="Current level on this ladder: " + " < ".join(SENIORITY_LEVELS))
    skills: list[str] = Field(
        default_factory=list, description="Up to 25 concrete skills, tools and domains, most important first."
    )
    locations: list[str] = Field(
        default_factory=list, description="Cities or countries the person lives in or wants to work in."
    )
    work_modes: list[WorkMode] = Field(
        default_factory=list, description="Only if the resume states a preference: remote, hybrid and/or onsite."
    )
    industries: list[str] = Field(default_factory=list, description="Industries worked in, e.g. fintech, healthcare.")
    summary: str = Field("", description="Two sentences on what this person does best, for judging job fit.")

    @field_validator("target_roles", "skills", "locations", "industries", mode="after")
    @classmethod
    def _clean_list(cls, values: list[str]) -> list[str]:
        seen: dict[str, str] = {}
        for value in values:
            text = " ".join(str(value).split()).strip(" ,;")
            if text and text.lower() not in seen:
                seen[text.lower()] = text
        return list(seen.values())[:40]

    @field_validator("work_modes", mode="after")
    @classmethod
    def _unique_modes(cls, values: list[str]) -> list[str]:
        return list(dict.fromkeys(values))

    @field_validator("years_experience", mode="after")
    @classmethod
    def _plausible_years(cls, value: float | None) -> float | None:
        if value is None:
            return None
        return round(min(max(float(value), 0.0), 60.0), 1)

    @property
    def empty(self) -> bool:
        return not (self.target_roles or self.skills or self.years_experience is not None)

    def as_prompt_text(self) -> str:
        """Compact profile for LLM prompts (the judge sees this, never the raw resume)."""
        lines = [
            f"Target roles: {', '.join(self.target_roles) or 'unspecified'}",
            f"Experience: {self.years_experience:g} years" if self.years_experience is not None else "Experience: unknown",
        ]
        if self.seniority:
            lines.append(f"Seniority: {self.seniority}")
        if self.skills:
            lines.append(f"Skills: {', '.join(self.skills[:25])}")
        if self.industries:
            lines.append(f"Industries: {', '.join(self.industries)}")
        if self.locations or self.work_modes:
            lines.append(f"Wants to work in: {', '.join(self.locations + list(self.work_modes))}")
        if self.summary:
            lines.append(f"Summary: {self.summary}")
        return "\n".join(lines)
