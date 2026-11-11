import pytest

from sales_call_qa.toolkit.evaluate import rate, wilson


@pytest.mark.parametrize(
    ("successes", "n", "low", "high"),
    [
        (38, 38, 0.908, 1.000),  # recall, Haiku v2
        (38, 46, 0.693, 0.909),  # precision, Haiku v2
        (38, 64, 0.471, 0.705),  # precision, Haiku v1
    ],
)
def test_wilson_matches_known_intervals(successes, n, low, high):
    assert wilson(successes, n) == pytest.approx((low, high), abs=0.001)


@pytest.mark.parametrize(("successes", "n"), [(0, 1), (1, 1), (0, 5), (5, 5), (38, 38)])
def test_wilson_stays_between_0_and_1(successes, n):
    # 0 out of n and n out of n are where rounding can push an end just past 0 or 1
    low, high = wilson(successes, n)
    assert 0.0 <= low <= high <= 1.0


def test_wilson_with_no_data_is_none():
    assert wilson(0, 0) is None


def test_rate_shows_share_counts_and_interval():
    assert rate(38, 46) == "83% (38/46, 69–91%)"
    assert rate(38, 38) == "100% (38/38, 91–100%)"


def test_rate_with_no_data_is_a_dash():
    assert rate(0, 0) == "–"
