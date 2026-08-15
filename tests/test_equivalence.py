"""A pair with any blocking-condition mismatch must be REJECTED, always.

These tests are the reason the gate can be trusted. They encode the failures that
would otherwise be invisible: a threshold that differs, a comparator that differs,
a resolution source that differs, a float where a Decimal string belongs, and a
Polymarket venue that does not match the one the file declares.

Run: pytest tests/test_equivalence.py -q
"""

from __future__ import annotations

import copy
import json

import pytest

from pairs.validator import (
    BLOCKING_CONDITIONS,
    PairFileError,
    validate_file,
    validate_pair,
)

FILE_VENUE = "us"


def _cond(k: str, p: str, match: bool = True) -> dict:
    return {"kalshi": k, "polymarket": p, "match": match}


def good_pair() -> dict:
    return {
        "pair_id": "CPI_AUG26_3PCT",
        "status": "VERIFIED",
        "category": "economic",
        "blocking": {
            "underlying_event": _cond("US CPI YoY Aug 2026", "US CPI YoY Aug 2026"),
            "metric": _cond("headline CPI-U NSA YoY", "headline CPI-U NSA YoY"),
            "threshold": _cond("3.0", "3.0"),
            "comparator": _cond("greater_than_or_equal", "greater_than_or_equal"),
            "observation_period": _cond("2026-08 (US Eastern)", "2026-08 (US Eastern)"),
            "resolution_source": _cond("US BLS CPI release", "US BLS CPI release"),
            "settlement_time": _cond("2026-09-10T12:30:00Z", "2026-09-10T12:30:00Z"),
        },
        "advisory_failures": [],
        "kalshi": {
            "ticker": "KXCPIYOY-26AUG-T3.0",
            "rulebook_version": "2026-07-14",
            "fee_multiplier_taker": "1",
            "fee_multiplier_maker": "0",
            "yes_token": "yes",
            "no_token": "no",
        },
        "polymarket": {
            "venue": "us",
            "condition_id": "0xabc",
            "yes_asset_id": "111",
            "no_asset_id": "222",
            "fee_coefficient_taker": "0.06",
            "fee_coefficient_maker": "-0.0125",
        },
        "live_windows": [],
        "verified_by": "manual",
        "verified_at": "2026-08-15T00:00:00Z",
        "notes": "Both resolve on the BLS initial print; neither adjusts for revisions.",
    }


def test_clean_pair_is_verified():
    r = validate_pair(good_pair(), FILE_VENUE)
    assert r.computed_status == "VERIFIED"
    assert r.structural_errors == []


@pytest.mark.parametrize("condition", BLOCKING_CONDITIONS)
def test_any_single_blocking_failure_rejects(condition):
    """One mismatch anywhere in the seven is fatal. No partial credit."""
    p = good_pair()
    p["blocking"][condition]["match"] = False
    p["status"] = "REJECTED"
    r = validate_pair(p, FILE_VENUE)
    assert r.computed_status == "REJECTED"
    assert condition in r.blocking_failures
    assert r.reason_codes


def test_comparator_mismatch_is_not_close_enough():
    """'3.0% or higher' vs 'exceeds 3.0%' differ only at the boundary -- still REJECTED.

    This is the case a similarity score would wave through at 96/100, and it is
    exactly the error that would invalidate the study.
    """
    p = good_pair()
    p["blocking"]["comparator"] = _cond("greater_than_or_equal", "greater_than", match=False)
    p["status"] = "REJECTED"
    r = validate_pair(p, FILE_VENUE)
    assert r.computed_status == "REJECTED"
    assert "COMPARATOR_MISMATCH" in r.reason_codes


def test_six_of_seven_passing_still_rejects():
    """No amount of other agreement rescues a differing resolution source."""
    p = good_pair()
    p["blocking"]["resolution_source"] = _cond("US BLS", "a data vendor", match=False)
    p["status"] = "REJECTED"
    r = validate_pair(p, FILE_VENUE)
    assert r.computed_status == "REJECTED"


def test_advisory_failure_downgrades_to_conditional_not_rejected():
    p = good_pair()
    p["advisory_failures"] = ["revision_policy"]
    p["status"] = "CONDITIONAL"
    r = validate_pair(p, FILE_VENUE)
    assert r.computed_status == "CONDITIONAL"
    assert r.structural_errors == []


def test_declared_status_must_match_computed():
    """A pair cannot be hand-marked VERIFIED while a condition says otherwise."""
    p = good_pair()
    p["blocking"]["threshold"]["match"] = False
    p["status"] = "VERIFIED"  # the lie
    r = validate_pair(p, FILE_VENUE)
    assert r.structural_errors
    assert any("disagrees" in e for e in r.structural_errors)


def test_missing_blocking_condition_is_structural_error():
    p = good_pair()
    del p["blocking"]["settlement_time"]
    r = validate_pair(p, FILE_VENUE)
    assert any("missing condition" in e for e in r.structural_errors)


def test_float_fee_coefficient_is_rejected():
    """Floats must never enter the fee model."""
    p = good_pair()
    p["polymarket"]["fee_coefficient_taker"] = 0.06  # a float, not a string
    r = validate_pair(p, FILE_VENUE)
    assert any("float" in e for e in r.structural_errors)


def test_zero_fee_multiplier_is_allowed_and_preserved():
    """Some Kalshi markets have a 0 taker multiplier. That is legal and must survive."""
    p = good_pair()
    p["kalshi"]["ticker"] = "KXBTCY-26DEC31"
    p["kalshi"]["fee_multiplier_taker"] = "0"
    r = validate_pair(p, FILE_VENUE)
    assert r.computed_status == "VERIFIED"
    assert r.structural_errors == []


def test_missing_fee_multiplier_is_structural_error():
    p = good_pair()
    del p["kalshi"]["fee_multiplier_taker"]
    r = validate_pair(p, FILE_VENUE)
    assert any("fee_multiplier_taker" in e for e in r.structural_errors)


def test_wrong_polymarket_venue_is_rejected():
    """Recording international while the file declares US invalidates the fee stage."""
    p = good_pair()
    p["polymarket"]["venue"] = "international"
    r = validate_pair(p, FILE_VENUE)
    assert any("different venues" in e for e in r.structural_errors)


def test_file_must_declare_a_single_polymarket_venue(tmp_path):
    doc = {"schema_version": "1.0", "pairs": []}  # no polymarket_venue
    f = tmp_path / "pairs.json"
    f.write_text(json.dumps(doc))
    with pytest.raises(PairFileError, match="polymarket_venue"):
        validate_file(f)


def test_duplicate_pair_ids_are_caught(tmp_path):
    a = good_pair()
    b = copy.deepcopy(a)
    doc = {"schema_version": "1.0", "polymarket_venue": "us", "pairs": [a, b]}
    f = tmp_path / "pairs.json"
    f.write_text(json.dumps(doc))
    results = validate_file(f)
    assert any("duplicate" in e for r in results for e in r.structural_errors)
