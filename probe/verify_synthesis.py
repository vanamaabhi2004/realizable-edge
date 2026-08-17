"""Verify the synthesised YES ask against Kalshi's OWN published ask.

This is the test §6.4 of the brief asks for -- "reconstruct the YES ask from the NO
book and assert it matches the venue's displayed ask" -- done against the API rather
than the website, because the website is blocked from India and because two
independent code paths agreeing is stronger evidence than a human squinting at a page.

Two independent sources inside Kalshi's own API:

  A) /markets            -> publishes yes_bid / yes_ask directly (top of book)
  B) /markets/{t}/orderbook -> bids only; we SYNTHESISE the ask as 1 - best_no_bid

If A and B disagree, the synthesis is wrong, and every ask in the study would be
wrong by a few cents with nothing ever raising an error.

    python -m probe.verify_synthesis
    python -m probe.verify_synthesis --n 15

Units matter: /markets publishes integer CENTS (yes_ask: 63), while orderbook_fp
publishes DOLLAR strings ("0.6300"). Comparing them without converting is its own
silent bug, so the conversion is explicit and asserted.
"""

from __future__ import annotations

import argparse
from decimal import Decimal

from probe.kalshi_book import ONE, parse_orderbook
from probe.run_kalshi import get

CENT = Decimal("0.01")


def to_dollars(market: dict, dollar_key: str, cent_key: str) -> Decimal | None:
    """Prefer an explicit *_dollars string; fall back to integer cents."""
    v = market.get(dollar_key)
    if v not in (None, ""):
        return Decimal(str(v))
    v = market.get(cent_key)
    if v in (None, ""):
        return None
    return Decimal(str(v)) * CENT


def liquid_markets(limit: int = 1000, want: int = 10) -> list[dict]:
    """Markets that actually have a two-sided top of book right now.

    Ranking on open_interest alone was the bug: the field is often absent, so
    everything sorted equal and the fallback returned an auto-generated shard
    market with an empty book. Filter on the thing we actually need -- a live
    two-sided quote -- then rank by volume.
    """
    status, body, _ = get(f"/markets?limit={limit}&status=open")
    if status != 200:
        print(f"could not list markets: HTTP {status}")
        return []

    markets = body.get("markets", [])
    print(f"{len(markets)} open markets returned")

    usable = []
    for m in markets:
        yb = to_dollars(m, "yes_bid_dollars", "yes_bid")
        ya = to_dollars(m, "yes_ask_dollars", "yes_ask")
        # A real two-sided quote: both present, non-zero, and not the degenerate
        # 0/100 that Kalshi shows for an empty book.
        if yb is None or ya is None:
            continue
        if yb <= 0 or ya >= ONE:
            continue
        m["_yes_bid_d"], m["_yes_ask_d"] = yb, ya
        usable.append(m)

    usable.sort(key=lambda m: int(m.get("volume") or 0), reverse=True)
    print(f"{len(usable)} have a live two-sided quote\n")
    return usable[:want]


def check(market: dict) -> tuple[str, str]:
    """Compare published ask (source A) against synthesised ask (source B)."""
    ticker = market["ticker"]
    published_ask = market["_yes_ask_d"]
    published_bid = market["_yes_bid_d"]

    status, body, _ = get(f"/markets/{ticker}/orderbook")
    if status != 200:
        return "ERROR", f"orderbook HTTP {status}"

    try:
        b = parse_orderbook(ticker, body)
    except Exception as e:  # noqa: BLE001
        return "ERROR", f"parse failed: {type(e).__name__}: {e}"

    if not b.no_bids:
        return "SKIP", "no NO bids -- cannot synthesise an ask"

    synth_ask = b.best_yes_ask
    synth_bid = b.best_yes_bid

    ask_delta = abs(synth_ask - published_ask)
    bid_delta = abs(synth_bid - published_bid) if synth_bid is not None else None

    print(f"  {ticker}")
    print(f"    volume={market.get('volume')}  oi={market.get('open_interest')}")
    print(f"    published  bid={published_bid}  ask={published_ask}")
    print(f"    synthesised bid={synth_bid}  ask={synth_ask}   (ask = 1 - {b.best_no_bid})")
    print(f"    ask delta={ask_delta}  bid delta={bid_delta}")

    if b.is_crossed():
        return "CROSSED", f"synth ask {synth_ask} < synth bid {synth_bid}"
    if ask_delta == 0:
        return "EXACT", ""
    if ask_delta <= CENT:
        return "WITHIN_1_TICK", f"delta={ask_delta} (book moved between the two calls)"
    return "MISMATCH", f"delta={ask_delta} -- SYNTHESIS IS WRONG, STOP AND FIX"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=10, help="markets to check")
    args = ap.parse_args()

    print("=" * 72)
    print("YES-ASK SYNTHESIS CROSS-CHECK")
    print("  A) /markets publishes yes_ask directly")
    print("  B) /markets/{t}/orderbook has bids only -> ask = 1 - best_no_bid")
    print("  These must agree. Nothing raises an error if they do not.")
    print("=" * 72 + "\n")

    markets = liquid_markets(want=args.n)
    if not markets:
        print("no markets with a live two-sided quote. Try again during US hours.")
        return 1

    results: dict[str, int] = {}
    for m in markets:
        verdict, note = check(m)
        results[verdict] = results.get(verdict, 0) + 1
        print(f"    -> {verdict} {note}\n")

    print("=" * 72)
    for k, v in sorted(results.items()):
        print(f"  {k:<14} {v}")

    bad = results.get("MISMATCH", 0) + results.get("CROSSED", 0)
    if bad:
        print("\n  SYNTHESIS IS WRONG. Do not build anything else until this is fixed.")
        return 2

    ok = results.get("EXACT", 0) + results.get("WITHIN_1_TICK", 0)
    if not ok:
        print("\n  Nothing verified -- all skipped. Re-run during US market hours.")
        return 1

    print(f"\n  Synthesis verified on {ok} markets. 1 - best_no_bid is correct.")
    print("  A delta of one tick is the book moving between two sequential HTTP")
    print("  calls, not a synthesis error -- the two sources are not simultaneous.")
    print("=" * 72)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
