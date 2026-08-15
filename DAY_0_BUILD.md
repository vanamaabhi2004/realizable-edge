# Day 0 — the build

Today you build **an instrument, not the recorder.** Everything here exists to answer
four questions that decide the shape of the next twenty days:

1. Can I reach both venues' public data, with no account?
2. Does my book reconstruction match reality?
3. How precise is my own measurement? (→ the jitter floor)
4. How fast can I poll Kalshi? (→ the poll interval → the Δ grid)

You cannot write the recorder before you know 3 and 4, because they determine what the
recorder is allowed to claim. Building the recorder first and discovering the poll ceiling
on day nine is the version of this project that fails.

**Time: about 5 hours.** Do the blocks in order — each unblocks the next.

---

## Setup — 5 minutes

```bash
mkdir -p ~/realizable-edge && cd ~/realizable-edge
git init
# unzip the provided files here, then:
python3 -m venv .venv && source .venv/bin/activate
pip install pytest websockets
python -m pytest tests/ -q          # expect 33 passed
git add -A && git commit -m "day zero: probe, pair schema, validator, preregistration"
```

The 33 tests pass with no network. They pin down the book-synthesis logic — including
the off-by-one-end bug that would otherwise corrupt every ask in the study silently.

---

## Block 1 — reachability, from your laptop. 15 minutes.

Before you spend a rupee on AWS.

```bash
python -m probe.run_kalshi
```

**What you want:** `HTTP 200` on `/exchange/status`, a book that parses, and a synthesised
YES ask that looks sane next to the bid.

**If you get 403:** Kalshi may geo-block Indian IPs even for public data. Not fatal — the
recorder runs in us-east-1 anyway. Note it and carry on; you'll retest in Block 3.

```bash
python -m probe.run_polymarket --discover
```

**Expect this to fail from an Indian ISP.** polymarket.com is blocked at the network level
under the MeitY order. That is not a signal about the project. It only means Polymarket
work happens on the box.

**Decision gate:** if Kalshi's orderbook parses *anywhere* — laptop or, later, EC2 — the
project is alive.

---

## Block 2 — AWS. 90 minutes.

Follow `AWS_DAY_ZERO.md` steps 1–6, with the India additions from `DAY_1_INDIA.md`:
AISPL/INR billing, 18% GST, and **enable the RBI e-mandate now** or your first invoice
silently fails mid-recording.

Launch the `t4g.small` today even though it will sit idle. A new-account vCPU limit is a
business-day turnaround and you must not meet it on the 17th.

---

## Block 3 — on the box. 60 minutes. **This is the important one.**

```bash
ssh -i ~/.ssh/recorder.pem ec2-user@<elastic-ip>
git clone <your repo> && cd realizable-edge
python3.12 -m venv .venv && source .venv/bin/activate && pip install pytest websockets

chronyc tracking                    # your clock IS the measurement instrument
python -m pytest tests/ -q
```

### 3a. Both venues reachable from us-east-1

```bash
python -m probe.run_kalshi
python -m probe.run_polymarket --discover
```

### 3b. Verify the synthesised ask against reality — the test you can't skip

The probe prints the reconstructed YES ask. It must match what the venue itself shows.
You can't load the Polymarket site from India, so use this instead — and it's a better
test anyway, because it runs unattended:

- **Kalshi:** compare the probe's `best_yes_ask` against the `yes_ask` field on the same
  market in `/markets/{ticker}`. Two independent paths through Kalshi's own data.
- **Polymarket:** compare the WebSocket-derived top of book against `GET /book?token_id=…`
  on the REST API.

Run it on several markets, hours apart. If these disagree, **stop and fix it** — every ask
in the study depends on this and nothing will raise an error when it's wrong.

### 3c. Latency → the jitter floor

```bash
python -m probe.run_kalshi --polls 80
```

Prints p50/p90/p99 and stdev of round-trip time, and a provisional jitter floor. **Write
the number down.** Latency is a constant delay and correctable; jitter is its spread and is
not. The spread is what sets the shortest divergence you're allowed to call real.

```bash
python -m probe.run_polymarket --assets <yes_id> <no_id> --seconds 300
```

Prints message-type counts, PONG count, inter-message intervals, and the spread between
venue timestamp and your arrival time. Two things to confirm: **PONGs are arriving** (a
silent stall must never look like a quiet market), and the arrival spread, which combines
with Kalshi's to give the floor.

### 3d. The rate-limit ramp → the poll interval → the Δ grid

```bash
python -m probe.run_kalshi --ramp
```

Ramps 1 → 12 req/s and stops at the first 429. Take **half** the clean ceiling, then:

```
poll_interval = (pairs × 2 endpoints) / safe_rate
```

That number sets your Δ grid, and **your smallest Δ must be larger than your poll
interval.** If the ceiling is low, cut pairs rather than stretching Δ — the fine-grained
end of the curve is where the interesting decay lives.

---

## Block 4 — the feasibility count. 90 minutes.

```bash
python -m probe.dump_markets --candidates
```

Writes `kalshi_markets.csv` and `poly_markets.csv`, and prints keyword-overlap groups.

**The grouping is a reading aid, not a verdict.** Shared words mean nothing. For each
candidate, open both rulebooks and check the seven blocking conditions by hand:
`underlying_event`, `metric`, `threshold`, `comparator`, `observation_period`,
`resolution_source`, `settlement_time`.

Fill in `pairs/verified_pairs.v1.json` — delete the template row — then:

```bash
python -m pairs.validator pairs/verified_pairs.v1.json
```

It refuses inconsistent entries and prints the decision rule: **≥15** proceed as specified ·
**6–14** proceed narrower and deeper · **<6** pivot to single-venue execution quality plus
the reliability study.

Count under the **rolling-roster rule** — each pair scoped to its own live window — not
"must survive to 31 August." That rule is fixed in the pre-registration *before* counting,
so the count can't be motivated by the answer you want.

**Optional accelerator:** the free pmxt archive (CC BY 4.0) has hourly order book snapshots
for both venues. Pull it and check whether your candidates showed *any* divergence
historically, and whether two-sided depth exists. An hour's work that could save you a
fortnight.

---

## Block 5 — commit the decisions. 30 minutes.

Fill the bracketed placeholders in `PREREGISTRATION.md` with today's measured numbers,
**before** you have any results to be tempted by:

- `T_JITTER` — from 3c, with the distribution it came from
- poll interval and the Δ grid — from 3d
- `T_STALE` — from the inter-message interval distribution
- Kalshi = polled REST, Polymarket = streamed WS, plus the alignment rule (comparison
  happens on the Kalshi poll grid, using `local_ts`)
- gap-threshold **sweep** {0.5¢, 1¢, 2¢, 3¢, 5¢} rather than a single chosen value
- verified pair count and today's roster

```bash
git add -A && git commit -m "day zero: measured jitter floor, poll interval, delta grid; pairs verified"
```

The commit timestamp is the proof, and it's worth more than any result you produce later.

---

## What you deliberately did NOT build today

No recorder. No S3 uploader. No Parquet writer. No CBBO engine. No public page.

Those are the 16th and 17th. Today produced four numbers and a verified pair list — and
without those four numbers, everything built on top would be uncalibrated.

---

## Tomorrow (16 Aug), in order

1. Adapter protocol — `stream()`, `parse()`, `health()`. Two transports, one interface:
   the REST poller and the WebSocket client. Writing the second is what proves the first
   is real.
2. `core/ladder.py` — promote `probe/kalshi_book.py` into the shared ladder class used by
   **both** live and replay. One definition of an order book, never two.
3. Polymarket adapter: hash validation, `PING` every 10s, backoff, resync.
4. Raw tape writer — verbatim bytes with arrival timestamp, zstd NDJSON, hourly rotation,
   nothing parsed. Capture is irreversible; interpretation is not.
5. Bounded queue with a drop counter. The socket reader never touches disk.

Then the 17th: Parquet, uploader, systemd, health, **start the recorder**. That is the only
date that matters.
