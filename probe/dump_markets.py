"""Dump both venues' open markets to CSV, for the manual pairing session.

This is a research aid, NOT a matcher. It does not decide equivalence, and it must
not: every pair is verified by hand against both rulebooks, across the seven
blocking conditions. The keyword grouping below exists only to put plausible
candidates near each other on screen so your eyes do less work.

Building an automated matcher here would be more code than value for ~20 pairs and
would contradict the restraint the rest of the design depends on.

Usage:
    python -m probe.dump_markets
    python -m probe.dump_markets --candidates    # also print keyword-overlap groups
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import urllib.request
from collections import defaultdict

KALSHI = "https://external-api.kalshi.com/trade-api/v2"
POLY = "https://clob.polymarket.com"
UA = {"User-Agent": "realizable-edge-research/0.1 (read-only public data)"}

STOP = {
    "will", "the", "be", "in", "on", "at", "to", "a", "an", "of", "for", "and", "or",
    "by", "is", "are", "was", "were", "this", "that", "before", "after", "than",
    "market", "markets", "what", "who", "when", "which", "how", "any", "have", "has",
}


def _get(url: str) -> dict:
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
        return json.loads(r.read().decode())


def kalshi_markets(pages: int = 5) -> list[dict]:
    out, cursor = [], None
    for _ in range(pages):
        url = f"{KALSHI}/markets?limit=1000&status=open"
        if cursor:
            url += f"&cursor={cursor}"
        body = _get(url)
        batch = body.get("markets", [])
        out.extend(batch)
        cursor = body.get("cursor")
        if not cursor or not batch:
            break
    return out


def poly_markets(pages: int = 5) -> list[dict]:
    out, cursor = [], ""
    for _ in range(pages):
        url = f"{POLY}/markets" + (f"?next_cursor={cursor}" if cursor else "")
        body = _get(url)
        batch = body.get("data", body if isinstance(body, list) else [])
        out.extend([m for m in batch if m.get("active") and not m.get("closed")])
        cursor = body.get("next_cursor") or ""
        if not cursor or cursor == "LTE=" or not batch:
            break
    return out


def keywords(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9.]+", (text or "").lower())
    return {w for w in words if w not in STOP and len(w) > 2}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--candidates", action="store_true",
                    help="print keyword-overlap groups to speed up manual review")
    args = ap.parse_args()

    print("pulling Kalshi...")
    k = kalshi_markets()
    print(f"  {len(k)} open Kalshi markets")
    print("pulling Polymarket...")
    p = poly_markets()
    print(f"  {len(p)} active Polymarket markets")

    with open("kalshi_markets.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["ticker", "title", "close_time", "open_interest", "volume",
                    "yes_bid", "yes_ask", "category"])
        for m in k:
            w.writerow([
                m.get("ticker"), m.get("title"), m.get("close_time"),
                m.get("open_interest"), m.get("volume"),
                m.get("yes_bid"), m.get("yes_ask"), m.get("category", ""),
            ])

    with open("poly_markets.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["condition_id", "question", "end_date", "yes_token_id",
                    "no_token_id", "min_tick", "category"])
        for m in p:
            toks = m.get("tokens") or []
            by = {t.get("outcome", "").lower(): t.get("token_id") for t in toks}
            w.writerow([
                m.get("condition_id"), m.get("question"), m.get("end_date_iso"),
                by.get("yes"), by.get("no"),
                m.get("minimum_tick_size"), m.get("category", ""),
            ])

    print("\nwrote kalshi_markets.csv and poly_markets.csv")

    if args.candidates:
        print("\n" + "=" * 70)
        print("KEYWORD-OVERLAP CANDIDATES  (a reading aid -- NOT a verdict)")
        print("=" * 70)
        index = defaultdict(list)
        for m in p:
            for kw in keywords(m.get("question")):
                index[kw].append(m)

        shown = 0
        for km in k:
            kws = keywords(km.get("title"))
            if not kws:
                continue
            scores: dict[str, int] = defaultdict(int)
            lookup = {}
            for kw in kws:
                for pm in index.get(kw, []):
                    cid = pm.get("condition_id")
                    scores[cid] += 1
                    lookup[cid] = pm
            best = sorted(scores.items(), key=lambda x: -x[1])[:2]
            best = [(c, s) for c, s in best if s >= 3]
            if not best:
                continue
            print(f"\nKALSHI  {km.get('ticker')}")
            print(f"        {km.get('title')}")
            for cid, s in best:
                print(f"  POLY  ({s} shared words) {lookup[cid].get('question')}")
                print(f"        condition_id={cid}")
            shown += 1
            if shown >= 60:
                print("\n  ...truncated at 60. Narrow by category and re-run.")
                break

        print("\n" + "=" * 70)
        print("Shared words mean NOTHING on their own. For each candidate, open both")
        print("rulebooks and check all seven blocking conditions by hand:")
        print("  underlying_event, metric, threshold, comparator,")
        print("  observation_period, resolution_source, settlement_time")
        print("Then record the verdict in pairs/verified_pairs.v1.json and run")
        print("  python -m pairs.validator pairs/verified_pairs.v1.json")
        print("=" * 70)


if __name__ == "__main__":
    main()
