"""The YES-ask synthesis test. This is the one that catches a whole class of error.

If the best NO bid is taken from the wrong end of the array, every ask in the study
is wrong and nothing raises. These tests pin the direction down.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from probe.kalshi_book import ONE, KalshiBook, parse_orderbook

# Realistic shape: ascending price, string fields, fractional sizes allowed.
PAYLOAD = {
    "orderbook": {
        "orderbook_fp": {
            "yes_dollars": [
                ["0.5800", "1200.00"],
                ["0.6000", "800.00"],
                ["0.6200", "450.50"],   # best YES bid = 0.62 (LAST)
            ],
            "no_dollars": [
                ["0.3300", "2000.00"],
                ["0.3500", "900.00"],
                ["0.3700", "300.00"],   # best NO bid = 0.37 (LAST)
            ],
        }
    }
}


def book() -> KalshiBook:
    return parse_orderbook("KXTEST", PAYLOAD)


def test_best_bids_come_from_the_last_element():
    b = book()
    assert b.best_yes_bid == Decimal("0.62")
    assert b.best_no_bid == Decimal("0.37")


def test_yes_ask_is_synthesised_from_the_no_book():
    """best_yes_ask = 1 - best_no_bid = 1 - 0.37 = 0.63. Never present in the response."""
    b = book()
    assert b.best_yes_ask == Decimal("0.63")
    assert b.best_no_ask == Decimal("0.38")


def test_book_is_not_crossed_and_spread_is_positive():
    b = book()
    assert b.yes_spread == Decimal("0.01")   # 0.63 ask - 0.62 bid
    assert not b.is_crossed()


def test_taking_the_first_element_instead_would_be_wrong():
    """Guard against the off-by-one-end bug, explicitly.

    If someone 'fixes' the code to read no_bids[0], best_yes_ask becomes 0.67 --
    a plausible-looking number that is wrong by 4 cents, forever, silently.
    """
    b = book()
    wrong = ONE - b.no_bids[0][0]
    assert wrong == Decimal("0.67")
    assert b.best_yes_ask != wrong


def test_yes_ask_ladder_is_cheapest_first_and_maps_the_no_ladder():
    b = book()
    assert b.yes_ask_ladder() == [
        (Decimal("0.63"), Decimal("300.00")),   # from NO bid 0.37
        (Decimal("0.65"), Decimal("900.00")),   # from NO bid 0.35
        (Decimal("0.67"), Decimal("2000.00")),  # from NO bid 0.33
    ]


def test_ladder_sizes_are_preserved_not_reordered():
    """The size must travel with its own price through the 1-p mapping."""
    b = book()
    for price, size in b.yes_ask_ladder():
        matching_no = ONE - price
        assert any(p == matching_no and s == size for p, s in b.no_bids)


def test_depth_at_or_better():
    b = book()
    ladder = b.yes_ask_ladder()
    assert b.depth_at_or_better(ladder, Decimal("0.63")) == Decimal("300.00")
    assert b.depth_at_or_better(ladder, Decimal("0.65")) == Decimal("1200.00")
    assert b.depth_at_or_better(ladder, Decimal("0.99")) == Decimal("3200.00")


def test_fractional_sizes_survive():
    b = book()
    assert b.yes_bids[-1][1] == Decimal("450.50")


def test_subpenny_prices_survive():
    p = {"orderbook": {"orderbook_fp": {
        "yes_dollars": [["0.6250", "10.00"]],
        "no_dollars": [["0.3725", "10.00"]],
    }}}
    b = parse_orderbook("KXSUB", p)
    assert b.best_yes_ask == Decimal("0.6275")


def test_float_input_is_rejected_loudly():
    p = {"orderbook": {"orderbook_fp": {
        "yes_dollars": [[0.62, "10.00"]],       # float -- the bug we refuse to allow
        "no_dollars": [["0.37", "10.00"]],
    }}}
    with pytest.raises(TypeError, match="float"):
        parse_orderbook("KXFLOAT", p)


def test_non_ascending_input_fails_loudly():
    """If Kalshi ever flips the ordering, we must break, not silently invert."""
    p = {"orderbook": {"orderbook_fp": {
        "yes_dollars": [["0.62", "1.00"], ["0.58", "1.00"]],
        "no_dollars": [["0.37", "1.00"]],
    }}}
    with pytest.raises(ValueError, match="ascending"):
        parse_orderbook("KXDESC", p)


def test_empty_side_returns_none_not_zero():
    """An empty book must be absent, not a price of zero -- zero is a real price here."""
    p = {"orderbook": {"orderbook_fp": {"yes_dollars": [], "no_dollars": []}}}
    b = parse_orderbook("KXEMPTY", p)
    assert b.best_yes_bid is None
    assert b.best_yes_ask is None
    assert b.yes_spread is None


def test_one_sided_book():
    """NO bids exist but no YES bids: we can price an ask but not a bid."""
    p = {"orderbook": {"orderbook_fp": {
        "yes_dollars": [],
        "no_dollars": [["0.40", "500.00"]],
    }}}
    b = parse_orderbook("KXONESIDE", p)
    assert b.best_yes_ask == Decimal("0.60")
    assert b.best_yes_bid is None
    assert b.yes_spread is None


def test_crossed_book_is_detected():
    p = {"orderbook": {"orderbook_fp": {
        "yes_dollars": [["0.70", "10.00"]],   # bid 0.70
        "no_dollars": [["0.40", "10.00"]],    # implies ask 0.60 -> crossed
    }}}
    b = parse_orderbook("KXCROSS", p)
    assert b.is_crossed()
