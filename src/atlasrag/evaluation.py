import math
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, model_validator


class QuestionCase(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    id: str = Field(min_length=1)
    question: str = Field(min_length=1, max_length=2000)
    relevant_sources: list[str]
    expected_answer_points: list[str]
    answerable: bool
    tags: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_labels(self) -> "QuestionCase":
        if self.answerable != bool(self.relevant_sources and self.expected_answer_points):
            raise ValueError("Answerable cases need sources and expected answer points")
        if not self.answerable and (self.relevant_sources or self.expected_answer_points):
            raise ValueError("Unanswerable cases cannot have relevance labels")
        return self


def load_cases(path: Path) -> list[QuestionCase]:
    cases = [
        QuestionCase.model_validate_json(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if not cases or len({case.id for case in cases}) != len(cases):
        raise ValueError("Dataset must contain unique question IDs")
    return cases


@dataclass(frozen=True)
class RetrievalMetrics:
    recall: float
    precision: float
    mrr: float
    ndcg: float
    hit_rate: float


def rank_metrics(ranked: Sequence[str | None], relevant: set[str], cutoff: int) -> RetrievalMetrics:
    if cutoff < 1 or not relevant:
        raise ValueError("A positive cutoff and relevance labels are required")
    hits = []
    seen: set[str] = set()
    for index, key in enumerate(ranked[:cutoff], start=1):
        if key is not None and key in relevant and key not in seen:
            hits.append(index)
            seen.add(key)
    dcg = sum(1 / math.log2(rank + 1) for rank in hits)
    ideal = sum(1 / math.log2(rank + 1) for rank in range(1, min(cutoff, len(relevant)) + 1))
    return RetrievalMetrics(
        len(hits) / len(relevant),
        len(hits) / cutoff,
        1 / hits[0] if hits else 0,
        dcg / ideal,
        float(bool(hits)),
    )


def percentile(samples: Sequence[float], quantile: float) -> float:
    if not samples or not 0 < quantile <= 1:
        raise ValueError("A sample and a quantile in (0, 1] are required")
    ordered = sorted(samples)
    return ordered[math.ceil(len(ordered) * quantile) - 1]
