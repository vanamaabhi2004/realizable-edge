"""Day-zero Polymarket probe: connect the WebSocket, prove the heartbeat, measure jitter.

    pip install websockets

Usage:
    python -m probe.run_polymarket --discover          # find liquid token ids
    python -m probe.run_polymarket --assets <id> <id>  # stream and measure

Expect this to FAIL from an Indian ISP -- polymarket.com is blocked at the network
level. That is not a signal about the project. Run it from the EC2 box in us-east-1,
which is where the recorder lives anyway.

Two things this establishes:
  - the heartbeat contract: send the text frame PING every 10s, server replies PONG.
    A silent stall must never be mistakable for a quiet market.
  - the arrival-time spread, which combines with Kalshi's round-trip spread to give
    the jitter floor.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import time
import urllib.request
from collections import Counter

WS_URL = "wss://ws-subscriptions-clob.polymarket.com/ws/market"
CLOB_REST = "https://clob.polymarket.com"
PING_INTERVAL = 10.0  # seconds -- Polymarket's documented application-level heartbeat


def discover(limit: int = 5) -> list[str]:
    """Pull a few active markets and return their CLOB token ids.

    A binary market has TWO asset ids (YES and NO). You must subscribe to BOTH, or
    half the executable liquidity is invisible and every depth number is understated.
    """
    req = urllib.request.Request(
        f"{CLOB_REST}/markets", headers={"User-Agent": "realizable-edge-research/0.1"}
    )
    with urllib.request.urlopen(req, timeout=20) as r:
        body = json.loads(r.read().decode())

    markets = body.get("data", body if isinstance(body, list) else [])
    ids: list[str] = []
    for m in markets:
        if not m.get("active") or m.get("closed"):
            continue
        toks = m.get("tokens") or []
        if len(toks) == 2 and all(t.get("token_id") for t in toks):
            print(f"  {m.get('question', '?')[:70]}")
            for t in toks:
                print(f"      {t.get('outcome', '?'):<5} {t['token_id']}")
            ids.extend(t["token_id"] for t in toks)
        if len(ids) >= limit * 2:
            break
    return ids


async def stream(asset_ids: list[str], seconds: int) -> None:
    import websockets  # imported here so --discover works without the dep

    print(f"connecting to {WS_URL}")
    print(f"subscribing to {len(asset_ids)} asset ids (both sides of each market)\n")

    kinds: Counter[str] = Counter()
    arrivals: list[float] = []      # ms between consecutive messages
    clock_gaps: list[float] = []    # local arrival minus venue timestamp, ms
    last = None
    pongs = 0
    t_end = time.time() + seconds

    async with websockets.connect(WS_URL, ping_interval=None, close_timeout=5) as ws:
        await ws.send(json.dumps({"assets_ids": asset_ids, "type": "market"}))

        async def heartbeat() -> None:
            nonlocal pongs
            while time.time() < t_end:
                await asyncio.sleep(PING_INTERVAL)
                try:
                    await ws.send("PING")
                except Exception:  # noqa: BLE001
                    return

        hb = asyncio.create_task(heartbeat())

        while time.time() < t_end:
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=20)
            except asyncio.TimeoutError:
                print("  !! 20s with no message and no PONG -- a silent stall looks")
                print("     exactly like a quiet market. This is why the heartbeat exists.")
                continue

            local_ns = time.time_ns()  # stamp FIRST, before any parsing

            if isinstance(raw, str) and raw.strip().upper() == "PONG":
                pongs += 1
                kinds["PONG"] += 1
                continue

            if last is not None:
                arrivals.append((local_ns - last) / 1e6)
            last = local_ns

            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                kinds["<unparseable>"] += 1
                continue

            for ev in msg if isinstance(msg, list) else [msg]:
                if not isinstance(ev, dict):
                    continue
                et = ev.get("event_type", "<none>")
                kinds[et] += 1
                if kinds[et] == 1:
                    print(f"  first '{et}': keys={sorted(ev.keys())}")
                    if et == "book":
                        print(f"      hash={ev.get('hash')} ts={ev.get('timestamp')}")
                        print(f"      bids={len(ev.get('bids', []))} asks={len(ev.get('asks', []))}")
                        print("      note: Polymarket DOES send asks. Kalshi does not.")
                ts = ev.get("timestamp")
                if ts:
                    try:
                        clock_gaps.append(local_ns / 1e6 - float(ts))
                    except (TypeError, ValueError):
                        pass

        hb.cancel()

    print("\n" + "=" * 70)
    print("MESSAGE TYPES")
    print("=" * 70)
    for k, v in kinds.most_common():
        print(f"  {k:<22} {v}")
    print(f"\n  PONGs received: {pongs}  (0 means the heartbeat contract is not working)")
    if not kinds.get("tick_size_change"):
        print("  no tick_size_change seen -- expected; it only fires near 0.96 / 0.04.")

    if arrivals:
        arrivals.sort()
        p = lambda q: arrivals[min(len(arrivals) - 1, int(len(arrivals) * q))]  # noqa: E731
        print("\n" + "=" * 70)
        print("INTER-MESSAGE INTERVAL (ms) -- informs the staleness threshold T_STALE")
        print("=" * 70)
        print(f"  n={len(arrivals)}  p50={p(0.50):.1f}  p90={p(0.90):.1f}  "
              f"p99={p(0.99):.1f}  max={arrivals[-1]:.1f}")

    if clock_gaps:
        spread = statistics.pstdev(clock_gaps)
        print("\n" + "=" * 70)
        print("VENUE TIMESTAMP vs LOCAL ARRIVAL (ms)")
        print("=" * 70)
        print(f"  median offset {statistics.median(clock_gaps):.0f}   stdev {spread:.0f}")
        print("  The MEDIAN is latency + clock offset and is NOT correctable across")
        print("  venues -- which is why all cross-venue timing uses local_ts only.")
        print("  The STDEV is jitter. Combine it with Kalshi's round-trip spread to")
        print("  set the jitter floor, then record both in PREREGISTRATION.md.")


def main() -> None:
    ap = argparse.ArgumentParser(description="Day-zero Polymarket websocket probe")
    ap.add_argument("--discover", action="store_true", help="list active token ids")
    ap.add_argument("--assets", nargs="*", default=[], help="CLOB token ids to stream")
    ap.add_argument("--seconds", type=int, default=120)
    args = ap.parse_args()

    ids = args.assets
    if args.discover or not ids:
        print("discovering active markets...\n")
        ids = discover()
        print(f"\nfound {len(ids)} token ids")
        if args.discover:
            return

    if not ids:
        print("no token ids -- cannot stream")
        return
    asyncio.run(stream(ids, args.seconds))


if __name__ == "__main__":
    main()
