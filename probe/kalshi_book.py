"""Kalshi order book parsing. Decimal end to end, never float.

Kalshi returns BIDS ONLY -- there are no asks in the response. The response carries
an `orderbook_fp` object with `yes_dollars` and `no_dollars`, each a list of
`[price_dollars, count_fp]` STRING pairs (strings so that subpenny prices and
fractional contract sizes survive).

Both arrays are ASCENDING by price, so the best bid is the LAST element, not the
first. Getting that backwards produces a book that is wrong in one direction
forever, with no error raised. That is the single most dangerous silent bug in
this project, which is why this module is tiny, pure, and heavily tested.

The synthesis rule, since YES and NO are the same instrument from opposite ends:

    a YES ask at price X  ==  a NO bid at (1 - X)
    a NO  ask at price Y  ==  a YES bid at (1 - Y)

so:

    best_yes_ask = ONE - best_no_bid
    best_no_ask  = ONE - best_yes_bid

and the full YES ask ladder is the NO bid ladder mapped through (1 - p) and reversed.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Iterable

ONE = Decimal("1")

# A price/size level. Both Decimal, always.
Level = tuple[Decimal, Decimal]


def _parse_levels(raw: Iterable[Any] | None) -> list[Level]:
    """Parse Kalshi's [[price_str, size_str], ...] into ascending Decimal levels.

    Rejects floats loudly. A float arriving here means someone json-parsed with
    parse_float, or hand-built a fixture wrong, and every price downstream would
    carry a rounding error that survives into the results.
    """
    if raw is None:
        return []
    out: list[Level] = []
    for i, lvl in enumerate(raw):
        if not isinstance(lvl, (list, tuple)) or len(lvl) < 2:
            raise ValueError(f"level {i}: expected [price, size], got {lvl!r}")
        price, size = lvl[0], lvl[1]
        for name, v in (("price", price), ("size", size)):
            if isinstance(v, float):
                raise TypeError(
                    f"level {i}: {name} is a float ({v!r}). Kalshi sends strings; "
                    f"parse the JSON without float coercion and keep Decimal end to end."
                )
        out.append((Decimal(str(price)), Decimal(str(size))))

    # Trust but verify the ascending contract -- if Kalshi ever changes it, fail loudly
    # rather than silently inverting every book.
    prices = [p for p, _ in out]
    if prices != sorted(prices):
        raise ValueError(
            "levels are not ascending by price. This module assumes Kalshi's "
            "documented ascending order (best bid last). Re-verify against the docs "
            "before changing this check."
        )
    return out


@dataclass(frozen=True)
class KalshiBook:
    """One side-complete view of a Kalshi market, synthesised from bids only."""

    ticker: str
    yes_bids: list[Level]  # ascending
    no_bids: list[Level]   # ascending

    # ---- best prices -----------------------------------------------------

    @property
    def best_yes_bid(self) -> Decimal | None:
        return self.yes_bids[-1][0] if self.yes_bids else None

    @property
    def best_no_bid(self) -> Decimal | None:
        return self.no_bids[-1][0] if self.no_bids else None

    @property
    def best_yes_ask(self) -> Decimal | None:
        """NOT in the response. Synthesised: 1 - best NO bid."""
        b = self.best_no_bid
        return None if b is None else ONE - b

    @property
    def best_no_ask(self) -> Decimal | None:
        b = self.best_yes_bid
        return None if b is None else ONE - b

    # ---- ladders ---------------------------------------------------------

    def yes_ask_ladder(self) -> list[Level]:
        """Full YES ask ladder, cheapest first. Derived from the NO bid ladder.

        NO bids ascend (best/highest last), so mapping through (1 - p) and
        reversing gives YES asks ascending from cheapest.
        """
        return [(ONE - p, s) for p, s in reversed(self.no_bids)]

    def no_ask_ladder(self) -> list[Level]:
        return [(ONE - p, s) for p, s in reversed(self.yes_bids)]

    def yes_bid_ladder(self) -> list[Level]:
        """YES bids, best (highest) first."""
        return list(reversed(self.yes_bids))

    # ---- sanity ----------------------------------------------------------

    @property
    def yes_spread(self) -> Decimal | None:
        bid, ask = self.best_yes_bid, self.best_yes_ask
        return None if bid is None or ask is None else ask - bid

    def is_crossed(self) -> bool:
        """True if the synthesised ask is below the bid -- should never happen.

        A crossed book means either the venue is momentarily inconsistent or, far
        more likely, the synthesis is wrong. Log it; do not silently use it.
        """
        s = self.yes_spread
        return s is not None and s < 0

    def depth_at_or_better(self, ladder: list[Level], limit_price: Decimal) -> Decimal:
        """Total size available at `limit_price` or cheaper, walking an ask ladder."""
        return sum((s for p, s in ladder if p <= limit_price), Decimal("0"))


def parse_orderbook(ticker: str, payload: dict[str, Any]) -> KalshiBook:
    """Build a KalshiBook from a /markets/{ticker}/orderbook response body.

    Handles the fixed-point `orderbook_fp` shape (yes_dollars / no_dollars).
    """
    ob = payload.get("orderbook", payload)
    fp = ob.get("orderbook_fp") or ob

    yes_raw = fp.get("yes_dollars", fp.get("yes"))
    no_raw = fp.get("no_dollars", fp.get("no"))

    if yes_raw is None and no_raw is None:
        raise ValueError(
            f"no recognisable book in payload keys {sorted(ob.keys())}. "
            f"Re-read the current docs -- the response shape may have changed."
        )

    return KalshiBook(
        ticker=ticker,
        yes_bids=_parse_levels(yes_raw),
        no_bids=_parse_levels(no_raw),
    )
