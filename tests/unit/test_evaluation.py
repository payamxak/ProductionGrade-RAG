import math

import pytest

from atlasrag.evaluation import percentile, rank_metrics


def test_rank_metrics_use_cutoff_and_deduplicate_labels() -> None:
    metrics = rank_metrics([None, "A", "A", "B", "C"], {"A", "B", "C"}, 4)
    assert metrics.recall == 2 / 3
    assert metrics.precision == 1 / 2
    assert metrics.mrr == 1 / 2
    assert metrics.ndcg == pytest.approx(
        (1 / math.log2(3) + 1 / math.log2(5)) / (1 + 1 / math.log2(3) + 1 / math.log2(4))
    )
    assert metrics.hit_rate == 1
    assert rank_metrics([None], {"X"}, 5).precision == 0
    with pytest.raises(ValueError):
        rank_metrics([], set(), 5)


def test_percentile_uses_nearest_rank() -> None:
    assert percentile([9, 4, 8, 6], 0.5) == 6
    assert percentile([9, 4, 8, 6], 0.95) == 9
