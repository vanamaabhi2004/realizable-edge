"""Day-zero Kalshi probe. Standard library only -- nothing to install.

Answers the four questions that decide the shape of the whole project:

  1. Is the public API reachable from here, with no API key?
  2. Does the book parse, and does the synthesised YES ask look sane?
  3. What is the round-trip latency DISTRIBUTION? (its spread is your jitter floor)
  4. What request rate can I sustain before Kalshi rate-limits me?
     (that sets the poll interval, which sets the whole delta grid)

Usage:
    python -m probe.run_kalshi                      # steps 1-3, polite
    python -m probe.run_kalshi --ticker KXSOMETHING # probe a specific market
    python -m probe.run_kalshi --ramp               # step 4, the rate-limit ramp

Run it from your laptop first (India). If Kalshi geo-blocks your home IP you will
see 403 here -- that is not fatal, re-run it from the EC2 box in us-east-1.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
import urllib.error
import urllib.request
from decimal import Decimal

from probe.kalshi_book import parse_orderbook

BASE = "https://external-api.kalshi.com/trade-api/v2"
UA = "realizable-edge-research/0.1 (day-zero probe; read-only public data)"


def get(path: str, timeout: float = 15.0) -> tuple[int, dict, float]:
    """GET a public endpoint. Returns (status, body, elapsed_seconds).

    parse_float=Decimal keeps any stray JSON number out of float land. Kalshi sends
    prices as strings, but this makes the guarantee structural rather than hopeful.
    """
    req = urllib.request.Request(f"{BASE}{path}", headers={"User-Agent": UA})
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            elapsed = time.perf_counter() - t0
            body = json.loads(r.read().decode(), parse_float=Decimal)
            return r.status, body, elapsed
    except urllib.error.HTTPError as e:
        return e.code, {"error": e.read().decode()[:400]}, time.perf_counter() - t0
    except Exception as e:  # noqa: BLE001 - day-zero probe, report anything
        return 0, {"error": f"{type(e).__name__}: {e}"}, time.perf_counter() - t0


# --------------------------------------------------------------------------
# 1. reachability
# --------------------------------------------------------------------------

def check_reachable() -> bool:
    print("=" * 70)
    print("1. REACHABILITY  (no API key sent)")
    print("=" * 70)
    status, body, dt = get("/exchange/status")
    print(f"  GET /exchange/status -> HTTP {status}  ({dt*1000:.0f} ms)")
    if status == 200:
        print(f"  {json.dumps(body)[:200]}")
        print("  OK: public market data is reachable without authentication.\n")
        return True
    if status == 403:
        print("  403 -- likely a geo-block on this IP.")
        print("  NOT fatal. Re-run from the EC2 box in us-east-1.\n")
    else:
        print(f"  {body}\n")
    return False


# --------------------------------------------------------------------------
# 2. book shape and YES-ask synthesis
# --------------------------------------------------------------------------

def pick_ticker() -> str | None:
    status, body, _ = get("/markets?limit=200&status=open")
    if status != 200:
        print(f"  could not list markets: HTTP {status}")
        return None
    markets = body.get("markets", [])
    print(f"  {len(markets)} open markets returned")
    # Prefer something with visible interest so the book is not empty.
    ranked = sorted(
        markets,
        key=lambda m: int(m.get("open_interest") or 0),
        reverse=True,
    )
    for m in ranked[:20]:
        t = m.get("ticker")
        st, body2, _ = get(f"/markets/{t}/orderbook")
        if st == 200:
            try:
                b = parse_orderbook(t, body2)
            except Exception:  # noqa: BLE001
                continue
            if b.yes_bids and b.no_bids:
                return t
    return ranked[0].get("ticker") if ranked else None


def check_book(ticker: str) -> None:
    print("=" * 70)
    print(f"2. BOOK SHAPE + YES-ASK SYNTHESIS  ({ticker})")
    print("=" * 70)
    status, body, dt = get(f"/markets/{ticker}/orderbook")
    if status != 200:
        print(f"  HTTP {status}: {body}\n")
        return

    print(f"  raw keys: {sorted((body.get('orderbook') or body).keys())}")
    b = parse_orderbook(ticker, body)

    print(f"\n  YES bids (ascending, best LAST): {b.yes_bids[-3:]}")
    print(f"  NO  bids (ascending, best LAST): {b.no_bids[-3:]}")
    print(f"\n  best YES bid = {b.best_yes_bid}")
    print(f"  best NO  bid = {b.best_no_bid}")
    print(f"  best YES ask = {b.best_yes_ask}   <- SYNTHESISED as 1 - best_no_bid")
    print(f"  YES spread   = {b.yes_spread}")

    if b.is_crossed():
        print("\n  !! CROSSED BOOK -- synthesis is probably wrong. Investigate before building.")
    print(f"\n  YES ask ladder (cheapest first): {b.yes_ask_ladder()[:5]}")
    print("\n  CHECK THIS BY EYE against the market page. If the ask here does not")
    print("  match the venue's displayed ask, stop and fix it before anything else.\n")


# --------------------------------------------------------------------------
# 3. latency distribution -> the jitter floor
# --------------------------------------------------------------------------

def measure_latency(ticker: str, n: int = 40, gap: float = 0.5) -> None:
    print("=" * 70)
    print(f"3. LATENCY DISTRIBUTION  ({n} sequential polls, {gap}s apart)")
    print("=" * 70)
    print("  Latency is a constant delay -- correctable. JITTER is its spread --")
    print("  not correctable, and it sets the floor below which you cannot claim")
    print("  a divergence is real.\n")

    times: list[float] = []
    fails = 0
    for i in range(n):
        st, _, dt = get(f"/markets/{ticker}/orderbook")
        if st == 200:
            times.append(dt * 1000)
        else:
            fails += 1
            print(f"    poll {i}: HTTP {st}")
        time.sleep(gap)

    if not times:
        print("  no successful polls\n")
        return

    times.sort()
    def pct(p: float) -> float:
        return times[min(len(times) - 1, int(len(times) * p))]

    print(f"  n={len(times)}  failures={fails}")
    print(f"  min    {times[0]:7.1f} ms")
    print(f"  p50    {pct(0.50):7.1f} ms")
    print(f"  p90    {pct(0.90):7.1f} ms")
    print(f"  p99    {pct(0.99):7.1f} ms")
    print(f"  max    {times[-1]:7.1f} ms")
    print(f"  stdev  {statistics.pstdev(times):7.1f} ms")

    # The snapshot could have been true anywhere within the round trip, so the
    # one-sided uncertainty is about half of it.
    floor = pct(0.99) / 2
    print(f"\n  => one-sided timing uncertainty at p99 ~= {floor:.0f} ms")
    print(f"  => provisional JITTER FLOOR: discard divergence events shorter than")
    print(f"     roughly {floor*2:.0f} ms once combined with Polymarket's arrival spread.")
    print("     Record this number in PREREGISTRATION.md TODAY, before any result.\n")


# --------------------------------------------------------------------------
# 4. rate-limit ramp -> the poll interval -> the delta grid
# --------------------------------------------------------------------------

def ramp(ticker: str) -> None:
    print("=" * 70)
    print("4. RATE-LIMIT RAMP")
    print("=" * 70)
    print("  Public limits are undocumented. Ramp politely and STOP at the first 429.")
    print("  Then run the recorder at roughly half the observed ceiling.\n")

    ceiling = None
    for rate in (1, 2, 4, 8, 12):
        window, sleep_for = 10, 1.0 / rate
        codes: dict[int, int] = {}
        lat: list[float] = []
        t_end = time.time() + window
        while time.time() < t_end:
            st, _, dt = get(f"/markets/{ticker}/orderbook", timeout=10)
            codes[st] = codes.get(st, 0) + 1
            if st == 200:
                lat.append(dt * 1000)
            if st == 429:
                break
            time.sleep(sleep_for)

        ok, limited = codes.get(200, 0), codes.get(429, 0)
        med = f"{statistics.median(lat):.0f} ms" if lat else "n/a"
        print(f"  {rate:>2} req/s -> 200:{ok:<4} 429:{limited:<3} other:"
              f"{sum(v for k, v in codes.items() if k not in (200, 429)):<3} median {med}")

        if limited:
            print(f"\n  RATE LIMITED at {rate} req/s. Ceiling is below this.\n")
            break
        ceiling = rate
        time.sleep(3)  # be a good citizen between steps

    if ceiling:
        safe = ceiling / 2
        print(f"  highest clean rate observed: {ceiling} req/s")
        print(f"  => use ~{safe:.1f} req/s for the recorder")
        print(f"\n  With P pairs and 2 endpoints each (orderbook + trades):")
        print(f"      poll_interval = (P * 2) / {safe:.1f}")
        for p in (5, 10, 20):
            print(f"      P={p:<3} -> {(p*2)/safe:5.1f} s per full sweep")
        print("\n  Your smallest delta MUST be larger than the poll interval.")
        print("  Put the measured interval and the resulting delta grid in")
        print("  PREREGISTRATION.md today.\n")


def main() -> int:
    ap = argparse.ArgumentParser(description="Day-zero Kalshi public API probe")
    ap.add_argument("--ticker", help="market ticker to probe (auto-picked if omitted)")
    ap.add_argument("--ramp", action="store_true", help="run the rate-limit ramp")
    ap.add_argument("--polls", type=int, default=40, help="latency samples (default 40)")
    args = ap.parse_args()

    if not check_reachable():
        print("Stopping: fix reachability first (try from EC2 us-east-1).")
        return 1

    ticker = args.ticker or pick_ticker()
    if not ticker:
        print("Could not find a usable ticker.")
        return 1
    print(f"  using ticker: {ticker}\n")

    check_book(ticker)
    measure_latency(ticker, n=args.polls)
    if args.ramp:
        ramp(ticker)

    print("=" * 70)
    print("Write down: jitter floor, safe rate, poll interval, delta grid.")
    print("Commit them to PREREGISTRATION.md BEFORE you look at any result.")
    print("=" * 70)
    return 0


if __name__ == "__main__":
    sys.exit(main())
