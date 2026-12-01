"""Instrument-blind validation.

Every instrument takes a turn as the blind one. The fitting set drops the held-out
instrument *and* every scan of any bale the held-out instrument touched, so a
bale scanned by several instruments cannot leak across the fold. Only the
component weights are solved for the blind scans (non-negative least squares
against the frozen basis); the basis is never refit. The worst round decides
acceptance, and a round that cannot be computed blocks release instead of
silently falling back to the fitted-scan error.
"""
import numpy as np
from scipy.optimize import nnls
from sklearn.decomposition import NMF

from src.domain.contract import bale_key
from src.domain.numeric import number


BANDS = ["nir_940", "nir_1050", "nir_1200", "nir_1450", "nir_1650"]
FIT_PARAMETERS = {"init": "nndsvda", "max_iter": 1600, "tol": 1e-4, "random_state": 14}


def spectra(rows):
    return np.asarray([[row[band] for band in BANDS] for row in rows], dtype=float) / 100.0


def fit_basis(rows, components):
    model = NMF(n_components=components, **FIT_PARAMETERS)
    model.fit(spectra(rows))
    return model.components_


def analyse(rows, components):
    """Return per-instrument blind rounds plus the worst-round verdict."""
    instruments = sorted({row["instrument"] for row in rows})
    if len(instruments) < 2:
        return {
            "status": "uncomputable",
            "worst_error": None,
            "reason": "Blind validation needs at least two instruments.",
            "rounds": [
                {
                    "instrument": instrument, "status": "uncomputable",
                    "reason": "Blind validation needs at least two instruments.",
                    "fit_rows": 0, "blind_rows": 0, "excluded_bales": [],
                }
                for instrument in instruments
            ],
        }

    rounds = []
    for held_out in instruments:
        blind_bales = sorted({bale_key(row["bale"]) for row in rows if row["instrument"] == held_out})
        fit_rows = [
            row for row in rows
            if row["instrument"] != held_out and bale_key(row["bale"]) not in blind_bales
        ]
        blind_rows = [row for row in rows if row["instrument"] == held_out]
        entry = {
            "instrument": held_out,
            "fit_rows": len(fit_rows),
            "blind_rows": len(blind_rows),
            "excluded_bales": blind_bales,
        }
        if len(fit_rows) < components:
            entry.update({
                "status": "uncomputable",
                "reason": "Too few unblinded scans remain to fit the basis.",
            })
            rounds.append(entry)
            continue
        try:
            basis = fit_basis(fit_rows, components)
            observed = spectra(blind_rows)
            weights = np.asarray([nnls(basis.T, row)[0] for row in observed])
            residual = observed - weights @ basis
            entry.update({
                "status": "computed",
                "error": number(np.linalg.norm(residual) / np.linalg.norm(observed)),
            })
        except (ValueError, np.linalg.LinAlgError) as error:
            entry.update({"status": "uncomputable", "reason": str(error)[:200]})
        rounds.append(entry)

    computed = [entry["error"] for entry in rounds if entry["status"] == "computed"]
    complete = all(entry["status"] == "computed" for entry in rounds)
    worst = max(computed) if complete and computed else None
    return {
        "status": "computed" if complete else "uncomputable",
        "worst_error": worst,
        "rounds": rounds,
    }
