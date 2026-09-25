"""Real career sites, for checking the adapters still work. Needs internet access:

    uv run pytest -m live
"""

import pytest

from jobscout.boards.check import check_sources
from jobscout.boards.companies.registry import load_seed_registry

pytestmark = pytest.mark.live

#: One company per common provider.
SAMPLE = ["Stripe", "Palantir Technologies", "OpenAI", "ServiceNow", "NVIDIA", "Amazon", "Microsoft", "Apple"]


def test_sample_boards_answer_with_postings():
    results, unresolved = check_sources(SAMPLE, registry=load_seed_registry())
    assert unresolved == []
    failing = [f"{r.company} ({r.source}): {r.error}" for r in results if not r.ok]
    assert not failing, "\n".join(failing)
    assert all(r.total_jobs > 0 for r in results), [(r.company, r.total_jobs) for r in results]
