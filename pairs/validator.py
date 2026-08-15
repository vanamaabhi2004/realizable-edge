"""Gate between the pair file and the funnel.

Nothing reaches the analysis unless it passes here. The validator is deliberately
strict and deliberately dumb: it enforces the seven blocking conditions of
PREREGISTRATION.md section 2 and nothing else. There is no fingerprint extraction,
no matcher, no rules parser, no similarity score. Equivalence is a conjunction,
not a continuum -- if the resolution source differs, no amount of other agreement
rescues the pair.

Usage:
    python -m pairs.validator pairs/verified_pairs.v1.json
    python -m pairs.validator pairs/verified_pairs.v1.json --strict   # exit 1 on any REJECTED

Import:
    from pairs.validator import load_verified
    pairs = load_verified("pairs/verified_pairs.v1.json")   # VERIFIED only, or raises
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

# The seven. Order is the order they are reported in. Changing this list is an
# amendment to the pre-registration, not a refactor.
BLOCKING_CONDITIONS: tuple[str, ...] = (
    "underlying_event",
    "metric",
    "threshold",
    "comparator",
    "observation_period",
    "resolution_source",
    "settlement_time",
)

ADVISORY_CONDITIONS: tuple[str, ...] = (
    "rounding_convention",
    "revision_policy",
    "cancellation_rules",
    "missing_or_delayed_data",
)

VALID_STATUS = {"VERIFIED", "CONDITIONAL", "REJECTED"}

REASON_CODES = {
    "underlying_event": "UNDERLYING_EVENT_MISMATCH",
    "metric": "METRIC_MISMATCH",
    "threshold": "THRESHOLD_MISMATCH",
    "comparator": "COMPARATOR_MISMATCH",
    "observation_period": "OBSERVATION_PERIOD_MISMATCH",
    "resolution_source": "RESOLUTION_SOURCE_MISMATCH",
    "settlement_time": "SETTLEMENT_TIME_MISMATCH",
}

# Fee fields must be exact decimal strings, never floats. A float here would
# silently reintroduce the rounding error the whole pipeline is built to avoid.
DECIMAL_STRING_FIELDS = (
    ("kalshi", "fee_multiplier_taker"),
    ("kalshi", "fee_multiplier_maker"),
    ("polymarket", "fee_coefficient_taker"),
    ("polymarket", "fee_coefficient_maker"),
)

REQUIRED_KALSHI = ("ticker", "rulebook_version", "fee_multiplier_taker",
                   "fee_multiplier_maker", "yes_token", "no_token")
REQUIRED_POLYMARKET = ("venue", "condition_id", "yes_asset_id", "no_asset_id",
                       "fee_coefficient_taker", "fee_coefficient_maker")


class PairFileError(Exception):
    """The pair file is structurally unusable. Not a rejected pair -- a broken file."""


@dataclass
class PairResult:
    pair_id: str
    declared_status: str
    computed_status: str
    blocking_failures: list[str] = field(default_factory=list)
    advisory_failures: list[str] = field(default_factory=list)
    structural_errors: list[str] = field(default_factory=list)
    reason_codes: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.structural_errors and self.declared_status == self.computed_status


def _require(obj: dict[str, Any], key: str, where: str, errors: list[str]) -> Any:
    if key not in obj:
        errors.append(f"{where}: missing required field '{key}'")
        return None
    return obj[key]


def _check_decimal_string(value: Any, where: str, errors: list[str]) -> None:
    """Fee coefficients must be strings parseable as Decimal. Floats are rejected."""
    if isinstance(value, float):
        errors.append(
            f"{where}: is a JSON float ({value!r}). Fee coefficients must be "
            f"decimal STRINGS -- float arithmetic on prices produces off-by-one-tick "
            f"errors that survive into results."
        )
        return
    if not isinstance(value, str):
        errors.append(f"{where}: expected a decimal string, got {type(value).__name__}")
        return
    try:
        Decimal(value)
    except InvalidOperation:
        errors.append(f"{where}: {value!r} is not a valid decimal")


def validate_pair(raw: dict[str, Any], file_polymarket_venue: str) -> PairResult:
    errors: list[str] = []
    pair_id = raw.get("pair_id") or "<missing pair_id>"
    declared = raw.get("status", "<missing status>")

    if declared not in VALID_STATUS:
        errors.append(
            f"status {declared!r} is not one of {sorted(VALID_STATUS)}. "
            f"There is no numeric equivalence score -- see PREREGISTRATION.md section 2."
        )

    # --- blocking conditions -------------------------------------------------
    blocking = raw.get("blocking")
    blocking_failures: list[str] = []
    if not isinstance(blocking, dict):
        errors.append("'blocking' must be an object containing all seven conditions")
    else:
        missing = [c for c in BLOCKING_CONDITIONS if c not in blocking]
        if missing:
            errors.append(
                f"'blocking' is missing condition(s): {', '.join(missing)}. "
                f"All seven must be recorded explicitly, including the ones that pass."
            )
        for cond in BLOCKING_CONDITIONS:
            entry = blocking.get(cond)
            if not isinstance(entry, dict):
                continue
            for venue_key in ("kalshi", "polymarket"):
                if venue_key not in entry:
                    errors.append(
                        f"blocking.{cond}: missing '{venue_key}' -- record what each "
                        f"venue's rulebook actually says, not just the verdict"
                    )
            match = entry.get("match")
            if not isinstance(match, bool):
                errors.append(f"blocking.{cond}.match must be true or false")
            elif match is False:
                blocking_failures.append(cond)

    # --- advisory conditions -------------------------------------------------
    advisory = raw.get("advisory_failures", [])
    if not isinstance(advisory, list):
        errors.append("'advisory_failures' must be a list (use [] when none)")
        advisory = []
    unknown_advisory = [a for a in advisory if a not in ADVISORY_CONDITIONS]
    if unknown_advisory:
        errors.append(
            f"unknown advisory condition(s): {', '.join(map(str, unknown_advisory))}. "
            f"Known: {', '.join(ADVISORY_CONDITIONS)}"
        )

    # --- venue identifiers and fee metadata ----------------------------------
    kalshi = raw.get("kalshi")
    if not isinstance(kalshi, dict):
        errors.append("'kalshi' block missing")
    else:
        for f in REQUIRED_KALSHI:
            _require(kalshi, f, "kalshi", errors)

    poly = raw.get("polymarket")
    if not isinstance(poly, dict):
        errors.append("'polymarket' block missing")
    else:
        for f in REQUIRED_POLYMARKET:
            _require(poly, f, "polymarket", errors)
        venue = poly.get("venue")
        if venue != file_polymarket_venue:
            errors.append(
                f"polymarket.venue is {venue!r} but the file declares "
                f"{file_polymarket_venue!r}. Polymarket US and Polymarket international "
                f"are different venues with different fee schedules and different users. "
                f"Mixing them silently invalidates both the equivalence gate and the "
                f"fee stage."
            )

    for block_name, field_name in DECIMAL_STRING_FIELDS:
        block = raw.get(block_name)
        if isinstance(block, dict) and field_name in block:
            _check_decimal_string(block[field_name], f"{block_name}.{field_name}", errors)

    # --- provenance ----------------------------------------------------------
    for f in ("verified_by", "verified_at", "category"):
        _require(raw, f, "pair", errors)

    live_windows = raw.get("live_windows")
    if not isinstance(live_windows, list):
        errors.append(
            "'live_windows' must be a list (use [] before recording starts). "
            "Every finding is scoped to the window where both venues had the pair live."
        )

    # --- computed status -----------------------------------------------------
    if blocking_failures:
        computed = "REJECTED"
    elif advisory:
        computed = "CONDITIONAL"
    else:
        computed = "VERIFIED"

    reason_codes = [REASON_CODES[c] for c in blocking_failures]

    if declared in VALID_STATUS and declared != computed:
        errors.append(
            f"declared status {declared!r} disagrees with the conditions as recorded "
            f"(computed {computed!r}). Fix the conditions or fix the status -- do not "
            f"leave them inconsistent."
        )

    return PairResult(
        pair_id=pair_id,
        declared_status=declared,
        computed_status=computed,
        blocking_failures=blocking_failures,
        advisory_failures=list(advisory),
        structural_errors=errors,
        reason_codes=reason_codes,
    )


def validate_file(path: str | Path) -> list[PairResult]:
    path = Path(path)
    try:
        doc = json.loads(path.read_text())
    except FileNotFoundError as exc:
        raise PairFileError(f"pair file not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise PairFileError(f"pair file is not valid JSON: {exc}") from exc

    if not isinstance(doc, dict):
        raise PairFileError("pair file must be a JSON object")

    venue = doc.get("polymarket_venue")
    if venue not in {"us", "international"}:
        raise PairFileError(
            "top-level 'polymarket_venue' must be exactly 'us' or 'international'. "
            "Pick one, state it in the README, record only that one."
        )

    pairs = doc.get("pairs")
    if not isinstance(pairs, list):
        raise PairFileError("'pairs' must be a list")

    seen: set[str] = set()
    results = []
    for raw in pairs:
        if not isinstance(raw, dict):
            raise PairFileError("every entry in 'pairs' must be an object")
        result = validate_pair(raw, venue)
        if result.pair_id in seen:
            result.structural_errors.append(f"duplicate pair_id {result.pair_id!r}")
        seen.add(result.pair_id)
        results.append(result)
    return results


def load_verified(path: str | Path) -> list[dict[str, Any]]:
    """Return only VERIFIED pairs. Raises if the file has any structural error.

    This is the function the funnel imports. A non-VERIFIED pair cannot reach the
    analysis through this door, and there is no other door.
    """
    results = validate_file(path)
    broken = [r for r in results if r.structural_errors]
    if broken:
        lines = [f"  {r.pair_id}: {e}" for r in broken for e in r.structural_errors]
        raise PairFileError(
            "pair file has structural errors; refusing to hand anything to the funnel:\n"
            + "\n".join(lines)
        )
    doc = json.loads(Path(path).read_text())
    verified_ids = {r.pair_id for r in results if r.computed_status == "VERIFIED"}
    return [p for p in doc["pairs"] if p.get("pair_id") in verified_ids]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Validate the verified-pairs file.")
    ap.add_argument("path", help="path to verified_pairs.v1.json")
    ap.add_argument("--strict", action="store_true",
                    help="exit non-zero if any pair is REJECTED (not just on errors)")
    args = ap.parse_args(argv)

    try:
        results = validate_file(args.path)
    except PairFileError as exc:
        print(f"FILE ERROR: {exc}", file=sys.stderr)
        return 2

    counts = {"VERIFIED": 0, "CONDITIONAL": 0, "REJECTED": 0}
    for r in results:
        counts[r.computed_status] += 1
        mark = "ok " if r.ok else "ERR"
        print(f"[{mark}] {r.computed_status:<11} {r.pair_id}")
        for code in r.reason_codes:
            print(f"          blocked: {code}")
        for adv in r.advisory_failures:
            print(f"          advisory: {adv}")
        for err in r.structural_errors:
            print(f"          ERROR: {err}")

    total = len(results)
    print(f"\n{total} candidates | {counts['VERIFIED']} verified | "
          f"{counts['CONDITIONAL']} conditional | {counts['REJECTED']} rejected")

    # The day-zero decision rule, printed so it cannot be quietly forgotten.
    v = counts["VERIFIED"]
    if v >= 15:
        print("=> >=15 verified: proceed as specified.")
    elif v >= 6:
        print(f"=> {v} verified (6-14): proceed with fewer pairs, go deeper "
              f"(more order sizes, more delta values, finer time buckets). "
              f"State the count prominently in the README.")
    else:
        print(f"=> {v} verified (<6): the cross-venue thesis is too thin. Pivot to "
              f"single-venue execution quality + the venue reliability study, which "
              f"the same recorder produces.")

    if any(r.structural_errors for r in results):
        return 2
    if args.strict and counts["REJECTED"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
