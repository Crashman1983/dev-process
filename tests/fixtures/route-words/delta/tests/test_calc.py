from src.calc import total


def test_total():
    assert total([1, 2]) == 3


def test_total_skips_none():
    assert total([1, None, 2]) == 3


def test_total_skips_only_none():
    assert total([0, None]) == 0


def test_total_empty():
    assert total([]) == 0
