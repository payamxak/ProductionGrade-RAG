from dataclasses import replace
from uuid import UUID

from atlasrag.config import Settings
from atlasrag.retrieval import Evidence, context_for, normalize_query, reciprocal_rank_fusion


def evidence(index: int, *, text: str = "one two", tokens: int = 2) -> Evidence:
    return Evidence(UUID(int=index), UUID(int=123), "Doc", text, None, None, index, tokens)


def test_fusion_preserves_retriever_scores_and_deduplicates() -> None:
    first = replace(evidence(1), lexical_score=0.72)
    second = evidence(2)
    third = evidence(3)
    result = reciprocal_rank_fusion(
        [first, second, first], [replace(second, distance=0.2), third, second], 60
    )
    assert [entry.chunk_id.int for entry in result] == [2, 1, 3]
    assert result[0].lexical_rank == 2 and result[0].vector_rank == 1
    assert result[0].distance == 0.2 and result[1].lexical_score == 0.72
    assert result[0].fusion_score == 1 / 62 + 1 / 61
    assert [entry.chunk_id.int for entry in reciprocal_rank_fusion([second], [first], 60)] == [1, 2]


def test_context_is_bounded_and_deduplicated() -> None:
    candidates = [
        evidence(1, tokens=65),
        evidence(2),
        evidence(3),
        evidence(4, text="other material"),
        evidence(5, text="separate source"),
    ]
    selected = context_for(candidates, Settings(max_context_tokens=64, final_context_top_k=5))
    assert [entry.chunk_id.int for entry in selected] == [2, 4]
    assert normalize_query(" what\n   now? ") == "what now?"
