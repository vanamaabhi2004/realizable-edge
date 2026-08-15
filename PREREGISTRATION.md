# PREREGISTRATION

Committed before any result was observed. Commit timestamp is the proof.

This document fixes every analytical choice in advance: what enters the study, what is
excluded, how each number is computed, and what a null result looks like. Nothing below
may be changed after the first result is inspected. If something must change, it is
appended as a dated amendment with a reason — never edited in place.

---

## 0. Scope

Two venues, taker side only, public market data, no live orders, no accounts used for
trading, backtest only.

- **Venue A:** Kalshi (US, CFTC-regulated DCM).
- **Venue B:** Polymarket US. *One* Polymarket. Polymarket international is a different
  venue with different users and a different fee schedule and is not recorded, not
  referenced, and not mixed in at any stage.

Recording window: from the recorder start timestamp (target 17 Aug 2026) until stop
(target 31 Aug 2026). Every finding is scoped to the window in which the relevant pair
was live on both venues simultaneously.

---

## 1. The question

> Of the cross-venue price divergence visible on screen, what fraction survives fees,
> depth limits, execution delay and quote fade?

**The headline study is best execution (routing), not arbitrage.** The measured object
is: *given an intent to buy N contracts of a verified pair, what does a price-priority
sweep across both venues cost, versus the better of the two single-venue executions?*
Only the ask side of each venue enters the headline. Arbitrage — which requires both
sides, both venues, and pre-funded capital at each — is reported as a clearly separated
secondary section with its own limitations.

---

## 2. Pair selection — decided before knowing which pairs are interesting

A pair enters the study only if **all seven blocking conditions pass**, verified manually
against both venues' published rulebooks:

1. `underlying_event` — the same real-world occurrence
2. `metric` — the same measured quantity (headline CPI ≠ core CPI)
3. `threshold` — the same number
4. `comparator` — the same relation ("3.0% or higher" ≠ "exceeds 3.0%")
5. `observation_period` — the same window, the same timezone
6. `resolution_source` — the same publishing authority
7. `settlement_time` — the same cutoff, timezone-explicit

Any failure ⇒ **REJECTED**. The pair does not enter the funnel at any stage.

Advisory conditions — rounding convention, revision policy, cancellation rules,
treatment of missing or delayed data — do not block, but any failure marks the pair
**CONDITIONAL**. Conditional pairs are recorded and analysed but excluded from the
headline figure and reported separately.

**No numeric equivalence score is used.** Equivalence is a conjunction, not a continuum.
A score invites reading 96/100 as "close enough," which is precisely the error that would
invalidate the study.

### 2.1 Rolling roster

Pairs are **not** required to survive the entire recording window. Each pair is scoped to
its own both-venues-live window. Pairs are added and removed as contracts are listed and
settle. Every add and remove is logged with a UTC timestamp and a reason
(`listed`, `resolved`, `delisted`, `renamed`, `went_silent`, `rulebook_changed`).

Rationale, fixed in advance: requiring survival across the whole fortnight selects for
long-dated contracts, which on these venues are systematically the thinnest and stalest
books. That would make the study a measurement of illiquid macro contracts rather than of
the venues. The roster is expected to churn; the churn log is a result, not an
embarrassment.

A stable spine of long-dated pairs (target ≥5) is maintained for the time-series view.

### 2.2 Required per-pair metadata

Recorded at verification time, re-checked daily:

`pair_id`, `status`, per-venue identifiers, `resolution_source`, `settlement_time_utc`,
`kalshi.rulebook_version`, `kalshi.fee_multiplier_taker`, `kalshi.fee_multiplier_maker`,
`polymarket.fee_coefficient_taker`, `polymarket.venue` (must be `us`), `category`,
`verified_by`, `verified_at`, `live_windows[]`.

Fee multipliers are per-market and can be zero. Recording them per pair is mandatory —
see §4.1.

---

## 3. Data integrity — what is excluded and why

- **`unreliable` windows.** Any window in which a venue's book failed its integrity check
  (Kalshi sequence gap; Polymarket hash mismatch against the reconstructed book) is
  flagged `unreliable` and excluded from all analysis. The excluded duration per venue is
  reported.
- **Staleness threshold.** A venue whose top-of-book has not updated within the staleness
  threshold is excluded from the CBBO at that instant, and the exclusion is logged. The
  threshold is fixed at **[T_STALE — set on day one from observed inter-message intervals,
  before any funnel result is computed; record the value and the distribution it came
  from here]**.
- **Jitter floor.** Feed jitter is measured over the first 48 hours. Any divergence
  window shorter than the measured jitter floor is discarded as observation noise, not a
  market event. Threshold and the measurement behind it are recorded here once measured:
  **[T_JITTER]**.
- **Simultaneous disconnects** across both venues are attributed to local network and
  excluded from venue-reliability figures. Lone disconnects are attributed to the venue
  and counted. This attribution is only valid because both feeds run on one instance.

### 3.1 Clock rule — fixed, non-negotiable

> **All cross-venue comparison uses `local_ts` (the recorder's arrival timestamp, ns,
> `chrony`-disciplined). `exchange_ts` is used exclusively for within-venue sequencing
> and for measuring per-venue latency.**

Both venues' clocks are outside our control, so any cross-venue Δ built on their
timestamps is uninterpretable. A cross-venue Δ built on a single recorder's arrival clock
is a well-defined measurement of one observer's simultaneous view of two books. Every
cross-venue timing claim in the README is stated in those terms.

---

## 4. The funnel — nested models, not independent subtractions

The five stages are **not** independent subtractions off the quoted divergence. Fees are a
function of transacted price, and walking the ladder changes the transacted price;
depth and delay entangle for the same reason. Stages are therefore defined as five
**nested cost models**, each strictly more realistic than the last:

| Model | Assumption set |
|---|---|
| **M1** | Unlimited size at top-of-book price. No fees. No delay. |
| **M2** | M1 + taker fees at the transacted price, per venue schedule |
| **M3** | M2 + real ladder depth; order walks the full book |
| **M4** | M3 + book state observed at T+Δ rather than T |
| **M5** | M4 + observed quote fade |

Stage attribution is defined as:

```
stage_k = cost(M_k) − cost(M_{k−1})
```

so the stages sum to the end-to-end difference **by construction**.

The nesting order (fees → depth → delay → fade) is an explicit choice, not a natural
fact. **The reversed nesting order is also computed and published as a robustness
check.** Where attribution differs materially between orderings, that is reported, not
resolved in favour of the flattering one.

### 4.1 Fee model

**Kalshi**, effective 7 Jul 2026:

```
taker = ceil_centicent( M_taker × 0.07   × C × P × (1−P) )   default M_taker = 1
maker = ceil_centicent( M_maker × 0.0175 × C × P × (1−P) )   default M_maker = 0
```

- Rounding is **up, to the nearest centicent, per fill** — not once on the aggregate.
  Ladder walks produce many fills; each rounds independently. This is modelled.
- `M_taker` is **zero on some markets**. The multiplier is read per pair from the
  published schedule and stored in `verified_pairs.v1.json`. Pairs whose Kalshi leg has
  `M_taker = 0` are reported separately from the pooled fee stage; pooling them silently
  would corrupt stage 2.

**Polymarket US**, effective 1 Jul 2026:

```
taker  = Θ_taker × C × p × (1−p)     Θ_taker = 0.06
maker  = Θ_maker × C × p × (1−p)     Θ_maker = −0.0125   (rebate)
```

- **Tier assumption:** all headline figures assume **tier 0** — no volume-based taker
  rebate. Polymarket US grants 10% / 25% / 50% taker rebates above $250K / $1M / $10M
  trailing-30-day volume. At the order sizes tested, a real counterparty is plausibly in
  a rebate tier, so tier 0 *overstates* Polymarket's cost. A single sensitivity line
  reports stage 2 at the 25% tier. No other tier is reported.

Maker fees and rebates are **out of scope** — everything here is taker-side. This is
stated rather than omitted, because the strategy space genuinely includes posting rather
than crossing, and Polymarket US pays a maker rebate where Kalshi's default maker
multiplier is zero.

Fee schedules are versioned in `execution/fees.py` with effective dates. If a schedule
changes mid-window, the change date is recorded and results are reported on both sides of
it.

---

## 5. Strategies

Deterministic functions from book state and order size to fills. **No fitted parameters
anywhere.**

| ID | Policy |
|---|---|
| S0 | Kalshi only — walk that ladder until filled or exhausted |
| S1 | Polymarket US only — same |
| S2 | Fixed 50/50 split — the naive baseline |
| S3 | Greedy price-priority sweep across both ladders, fee-adjusted, cheapest first |
| S4 | S3 with delay — first leg at T, second leg against the book at T+Δ |

**Baseline is `max(S0, S1)`** — the better single venue, never the worse.

### 5.1 Baseline-cannot-fill rule

When the baseline venue cannot fill the requested size, its average fill price is
undefined and no price comparison is made. Fixed in advance:

- **Fill rate is reported alongside price at every size, always.**
- Price improvement is computed **only on the subset of observations where the baseline
  filled completely**, and the size of that subset is reported next to every figure.
- **Capacity is a first-class reported metric**, on all observations: maximum size
  fillable single-venue vs maximum size fillable routed, per pair per observation.

Capacity is not a fallback metric. If routing yields ~0 bps of price improvement but
materially raises maximum executable size, that is the finding, and it is reported with
the same prominence as any price result.

### 5.2 Order sizes

Sizes are specified in **notional dollars**: $10K, $25K, $50K, $100K, $250K, $500K, $1M.

Conversion to contracts uses the **top-of-book ask price on the cheaper venue at the
observation timestamp**, floor to the venue's minimum increment. Fractional contract
sizes exist on Kalshi and are preserved.

Sizes at which neither venue can fill are expected and are reported as such. A table
showing that $1M cannot be filled on either venue is a real result about the asset class.

### 5.3 Δ sweep

Δ ∈ **{0, 50ms, 100ms, 250ms, 500ms, 1s}**, fixed here, swept in full, published in
full. Reporting "the best Δ" is cherry-picking. The decay curve is itself the finding.

Stage 4 is labelled **"quote survival at Δ"** everywhere, never "what you would have
gotten." Replaying the book at T+Δ measures whether the quote survived; it does not
simulate a fill, because a real order would have consumed liquidity and possibly
provoked a reaction.

---

## 6. Sampling and statistics

- **Block sampling.** At most **one observation per pair per hour**. Order-book states
  are heavily autocorrelated; treating second-by-second samples as independent
  observations would be an error.
- **Excluded hours.** An observation is excluded if the book on either venue has not
  changed since the previous hourly observation for that pair (a frozen book carries no
  information and inflates N).
- **Nominal and effective N are both reported**, at every figure.
- **Bootstrap is by block, never by row.** Block length: **[L_BLOCK — fixed on day one
  from the measured autocorrelation of top-of-book, before any funnel result; record the
  value and the autocorrelation estimate here]**.
- **Per-pair before pooled.** The headline table is per-pair. The pooled figure is
  secondary, and pooling weights **each pair equally**, not each observation — otherwise
  the chattiest pair writes the result.
- **Distributions, never a lone average.** Every figure reports median, p25, p75, p90,
  worst case, best case, N (nominal and effective), % of cases where routing helped, and
  % where it hurt.

---

## 7. Metrics reported at each stage

For each (pair, order size, Δ), at each nested model M1–M5:

`avg_fill_price`, `total_cost`, `fill_rate`, `unfilled_notional`, `venue_split`,
`levels_consumed_per_venue`, `fee_paid_per_venue`, `max_fillable_size_single_venue`,
`max_fillable_size_routed`, `improvement_bps_vs_max(S0,S1)`, `baseline_filled` (bool).

Plus, per divergence event: start ts, end ts, duration, max spread, mean spread, venues
involved, executable notional, reliability state at both venues.

---

## 8. What a null result looks like — and the commitment to publish it

A null result is any of:

- Quoted divergence is already near zero — the venues are effectively one market.
- Quoted divergence is material but realizable edge after M5 is not distinguishable from
  zero at the reported effective N.
- Routing provides neither price improvement nor capacity improvement over
  `max(S0, S1)`.

**Each of these is published in exactly the same format, with the same prominence, as a
positive result.** The waterfall chart, the per-pair table, the capacity table and the
venue reliability table are produced and published regardless of what they contain.
The README's Findings section is written to accommodate any of them.

If fewer than 6 verified pairs exist at day zero under the §2 rules, the study pivots —
before any recording — to single-venue execution quality plus the venue reliability
study, using the same recorder and the same rigour, with a narrower claim. That pivot
decision is made on the count alone, and the count is made under §2.1's rolling-roster
rule, which is fixed here before counting.

---

## 9. Limitations — committed in advance, to appear in the README verbatim

1. Stage 4 measures **quote survival at Δ**, not fill simulation.
2. **Market impact is ignored.** The simulation does not model the price impact of our
   own order, so every measured saving is an **upper bound**.
3. Even for a VERIFIED pair, the two contracts are **not fungible instruments**. Kalshi
   settles USD from a bank; Polymarket settles USDC on-chain. Capital cannot move between
   venues in minutes, so any measured saving is available only to someone already holding
   pre-funded balances at both. The idle-capital cost of that is real and is **not
   measured here**.
4. **Taker-side only.** Posting rather than crossing is a genuine part of the strategy
   space and is out of scope.
5. **Cross-venue timing is uncertain** and is stated as such, never as fact. See §3.1.
6. N pairs is not the whole market; findings do not generalise beyond the recorded set.
7. Simultaneous disconnects are excluded as local network events, which slightly
   flatters both venues' reliability figures.
8. Fee model assumes **tier 0** on Polymarket US (§4.1).
9. Single recording instance in one region; a region-level outage is accepted and
   documented rather than engineered around.

---

## 10. Amendments

Appended only. Dated. With a reason. Never edited in place.

*(none yet)*
