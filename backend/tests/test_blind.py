import numpy as np
import pytest

from src.domain.algorithm import evaluate
from src.domain.blind import analyse
from src.domain.contract import Parameters, bale_key
from src.domain.decision import handoff
from src.domain.fixture import sample_rows


def test_fixture_is_deterministic_and_spans_instruments():
    first = sample_rows()
    second = sample_rows()
    assert first == second
    assert len({row["instrument"] for row in first}) == 3
    assert len(first) >= 35


def test_fixture_has_cross_instrument_bales():
    rows = sample_rows()
    instruments_by_bale = {}
    for row in rows:
        instruments_by_bale.setdefault(row["bale"], set()).add(row["instrument"])
    shared = [bale for bale, used in instruments_by_bale.items() if len(used) > 1]
    assert shared, "Blind validation is only meaningful with cross-instrument bales."


def test_evaluate_reports_weights_and_bale_identity():
    rows = sample_rows()
    result = evaluate(rows, Parameters(components=2))
    assert result["metrics"]["relative_error"] <= 0.08
    record = result["records"][0]
    assert {"id", "instrument", "bale", "weight_1", "weight_2"} <= set(record)
    assert abs(record["weight_1"] + record["weight_2"] - 1.0) < 1e-5


def test_blind_rounds_exclude_all_scans_of_blind_bales():
    rows = sample_rows()
    validation = analyse(rows, 2)
    assert validation["status"] == "computed"
    # Each round fits on strictly fewer rows than the full set.
    for entry in validation["rounds"]:
        assert entry["status"] == "computed"
        assert entry["excluded_bales"]
        assert entry["fit_rows"] + entry["blind_rows"] < len(rows)
    assert validation["worst_error"] == max(
        entry["error"] for entry in validation["rounds"]
    )


def test_blind_rounds_cannot_leak_a_shared_bale():
    rows = sample_rows()
    validation = analyse(rows, 2)
    bale_instruments = {}
    for row in rows:
        bale_instruments.setdefault(row["bale"], set()).add(row["instrument"])
    for entry in validation["rounds"]:
        held_out = entry["instrument"]
        shared = {
            bale for bale, used in bale_instruments.items()
            if held_out in used and len(used) > 1
        }
        # Every cross-instrument bale the held-out instrument touched must be listed as excluded.
        assert shared <= set(entry["excluded_bales"])


def test_single_instrument_batch_is_uncomputable_and_blocks_release():
    rows = [
        {"id": f"r{i}", "instrument": "nir-a", "bale": f"b{i}",
         **{band: 30.0 + i for band in ("nir_940", "nir_1050", "nir_1200", "nir_1450", "nir_1650")}}
        for i in range(10)
    ]
    validation = analyse(rows, 2)
    assert validation["status"] == "uncomputable"
    assert validation["worst_error"] is None
    result = evaluate(rows, Parameters(components=2))
    gate = handoff(result, validation)
    assert gate["eligible"] is False
    assert gate["release_blocked"] is True
    assert gate["action"] == "hold_release"


def test_failed_blind_round_falls_back_to_rescan():
    # Two instruments observe incompatible spectral shapes: a basis fit on one
    # cannot reconstruct the other, so the blind round fails.
    rng = np.random.default_rng(3)
    rows = []
    for i in range(40):
        base = np.array([30, 40, 50, 60, 40]) + rng.normal(0, 1, 5)
        instrument = "nir-a" if i % 2 else "nir-b"
        # nir-b sees a shape that is not in the span of nir-a's two textures.
        level = base if instrument == "nir-a" else np.array([70, 10, 65, 5, 75]) + rng.normal(0, 1, 5)
        rows.append({
            "id": f"r{i}", "instrument": instrument, "bale": f"b{i}",
            **dict(zip(("nir_940", "nir_1050", "nir_1200", "nir_1450", "nir_1650"), level)),
        })
    validation = analyse(rows, 2)
    result = evaluate(rows, Parameters(components=2))
    gate = handoff(result, validation)
    assert gate["computation"] == "computed"
    assert gate["eligible"] is False
    assert gate["action"] == "rescan_mixed_bales"


def test_blind_rounds_group_cross_instrument_scans_by_normalized_bale():
    # The same physical bale is scanned by nir-a and nir-b under different scan
    # suffixes. Hiding nir-a must also drop nir-b's scan of that bale.
    rng = np.random.default_rng(9)
    rows = []
    for i in range(30):
        clean = np.array([30, 40, 50, 60, 40]) + rng.normal(0, 1, 5)
        bale = f"bale-{i:03d}"
        for scan, instrument in ((1, "nir-a"), (2, "nir-b")):
            observed = clean + (0.5 if instrument == "nir-b" else 0.0) + rng.normal(0, 0.2, 5)
            rows.append({
                "id": f"{bale}-{instrument}-{scan}", "instrument": instrument,
                "bale": f"{bale}-s{scan}",
                **dict(zip(("nir_940", "nir_1050", "nir_1200", "nir_1450", "nir_1650"), observed)),
            })
    validation = analyse(rows, 2)
    a_round = next(entry for entry in validation["rounds"] if entry["instrument"] == "nir-a")
    # Every nir-b scan shares a bale with nir-a, so all are excluded from fitting.
    assert a_round["excluded_bales"] == sorted({f"bale-{i:03d}" for i in range(30)})
    assert a_round["fit_rows"] == 0
    assert a_round["status"] == "uncomputable"


def test_bale_key_groups_scan_suffixes():
    assert bale_key("bale-001-s2") == bale_key("bale-001")
    assert bale_key("bale-001") == "bale-001"
    assert bale_key("bale-001-re_3") == "bale-001"
    assert bale_key("bale-001-scan4") == "bale-001"
