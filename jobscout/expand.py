"""Role -> search terms: "Product Designer" -> ["Product Designer", "UX Designer", "UI/UX Designer"].

Career sites that search by keyword only find what they're asked for, so a
role gets the other titles employers use for it. Cached, and the user can
edit the result (it's saved as the search's ``search_terms``).
"""

from __future__ import annotations

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from .llm import LLM

ROLE = "role_expander"
PROMPT_VERSION = "expand-v1"
MAX_TERMS = 6

SYSTEM_PROMPT = """You help search company career sites. Given the roles a candidate wants, list the search keywords that would find those openings: the roles themselves first, then the other job titles and abbreviations employers commonly use for the same work (e.g. "Product Designer" -> "UX Designer", "UI/UX Designer"; "Registered Nurse" -> "RN", "Staff Nurse").
Rules: at most 6 terms; each 1-4 words; no seniority words (Senior, Lead, II); no locations; don't widen into different jobs."""


class RoleExpansion(BaseModel):
    terms: list[str] = Field(default_factory=list)


def expand_roles(llm: LLM, roles: list[str], *, context: str = "") -> list[str]:
    """Roles first, then the model's extra terms, deduplicated and capped. Raises on LLM failure."""
    if not roles:
        return []
    ask = f"Roles: {', '.join(roles)}"
    if context:
        ask += f"\nAbout the candidate: {context}"
    reply = llm.structured(ROLE, RoleExpansion, [SystemMessage(SYSTEM_PROMPT), HumanMessage(ask)],
                           prompt_version=PROMPT_VERSION, cache_input=ask)
    seen: dict[str, str] = {}
    for term in [*roles, *reply.terms]:
        text = " ".join(str(term).split()).strip(" ,;\"'")
        if text and 1 <= len(text.split()) <= 5 and text.lower() not in seen:
            seen[text.lower()] = text
    return list(seen.values())[: max(MAX_TERMS, len(roles))]
