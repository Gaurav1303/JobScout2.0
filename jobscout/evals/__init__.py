"""Measure the relevance judge on labelled cases, to compare providers and models.

``run_judge_eval(llm)`` scores every case in ``judge_cases.yaml`` with the
configured ``relevance_judge`` model (no cache) and reports precision and
recall of "belongs in the email", plus how well scores separate the two.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from importlib import resources

import yaml

from .. import judge
from ..boards.models import Job
from ..criteria import Criteria
from ..llm import LLM
from ..profile.schema import Profile


@dataclass
class CaseResult:
    profile: str
    title: str
    location: str
    expected: bool
    fit_score: int | None
    reason: str

    def predicted(self, threshold: int) -> bool | None:
        return None if self.fit_score is None else self.fit_score >= threshold


@dataclass
class EvalReport:
    model: str
    threshold: int
    cases: list[CaseResult] = field(default_factory=list)
    calls: int = 0
    seconds: float = 0.0
    failures: list[str] = field(default_factory=list)

    def _counts(self) -> tuple[int, int, int, int, int]:
        tp = fp = fn = tn = unscored = 0
        for case in self.cases:
            got = case.predicted(self.threshold)
            if got is None:
                unscored += 1
            elif got and case.expected:
                tp += 1
            elif got:
                fp += 1
            elif case.expected:
                fn += 1
            else:
                tn += 1
        return tp, fp, fn, tn, unscored

    @property
    def precision(self) -> float:
        tp, fp, *_ = self._counts()
        return tp / (tp + fp) if tp + fp else 0.0

    @property
    def recall(self) -> float:
        tp, _, fn, *_ = self._counts()
        return tp / (tp + fn) if tp + fn else 0.0

    @property
    def accuracy(self) -> float:
        tp, fp, fn, tn, unscored = self._counts()
        return (tp + tn) / len(self.cases) if self.cases else 0.0

    @property
    def unscored(self) -> int:
        return self._counts()[4]

    def mean_score(self, expected: bool) -> float:
        scores = [c.fit_score for c in self.cases if c.expected is expected and c.fit_score is not None]
        return sum(scores) / len(scores) if scores else 0.0

    def mistakes(self) -> list[CaseResult]:
        return [c for c in self.cases if c.predicted(self.threshold) is not c.expected]

    def summary(self) -> str:
        return (f"{self.model}: precision {self.precision:.0%}, recall {self.recall:.0%}, accuracy {self.accuracy:.0%} "
                f"on {len(self.cases)} cases; mean fit {self.mean_score(True):.0f} (should match) vs "
                f"{self.mean_score(False):.0f} (shouldn't); {self.unscored} unscored; {self.calls} calls in {self.seconds:.1f}s"
                + (f"\nFirst failure: {self.failures[0]}" if self.failures else ""))


def load_cases() -> tuple[dict[str, Profile], list[dict]]:
    text = resources.files("jobscout.evals").joinpath("judge_cases.yaml").read_text()
    data = yaml.safe_load(text)
    profiles = {name: Profile.model_validate(spec) for name, spec in data["profiles"].items()}
    return profiles, list(data["cases"])


def run_judge_eval(llm: LLM, *, threshold: int = 60, profiles_filter: list[str] | None = None) -> EvalReport:
    profiles, cases = load_cases()
    report = EvalReport(model=llm.model_settings(judge.ROLE).describe(), threshold=threshold)
    started = time.monotonic()
    now = datetime.now(UTC)
    for name, profile in profiles.items():
        if profiles_filter and name not in profiles_filter:
            continue
        mine = [c for c in cases if c["profile"] == name]
        jobs = [Job(company=c.get("company", "Examplecorp"), title=c["title"], url=f"https://example.test/{name}/{i}",
                    source="eval", external_id=f"{name}-{i}", posted_at=now, locations=(c["location"],),
                    description=c.get("description", "")) for i, c in enumerate(mine)]
        criteria = Criteria(roles=profile.target_roles, locations=profile.locations, work_modes=list(profile.work_modes),
                            years_experience=profile.years_experience)
        candidate = judge.candidate_text(profile, criteria)
        verdicts = {}
        for start in range(0, len(jobs), judge.BATCH_SIZE):
            result = judge.judge_batch(llm, candidate, jobs[start : start + judge.BATCH_SIZE])
            verdicts.update({sj.job.external_id: sj for sj in result.scored})
            if result.failure:
                report.failures.append(result.failure)
        for case, job in zip(mine, jobs, strict=True):
            sj = verdicts.get(job.external_id)
            report.cases.append(CaseResult(name, case["title"], case["location"], bool(case["fit"]),
                                           sj.fit_score if sj else None, sj.reason if sj else ""))
    report.calls = llm.calls
    report.seconds = time.monotonic() - started
    return report
