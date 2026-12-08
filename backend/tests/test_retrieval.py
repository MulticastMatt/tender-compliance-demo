from app.retrieval import rrf


def test_rrf_rewards_items_in_both_lists():
    fused = rrf([[1, 2, 3], [3, 4, 1]])
    ids = [i for i, _ in fused]
    assert ids[0] == 1  # ranked high in both
    assert ids.index(3) < ids.index(2)  # 3 appears in both lists, 2 in one


def test_rrf_handles_empty_lists():
    assert rrf([[], []]) == []
    assert [i for i, _ in rrf([[7], []])] == [7]
