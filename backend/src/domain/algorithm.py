"""Recover nonnegative component spectra and per-bale contribution weights."""
import numpy as np
from sklearn.decomposition import NMF

from src.domain.blind import BANDS, FIT_PARAMETERS, spectra
from src.domain.numeric import number


def evaluate(rows, params):
    values = spectra(rows)
    if np.linalg.norm(values) < 1e-12:
        raise ValueError("At least one reference spectrum must have positive reflectance.")
    factor = NMF(n_components=params.components, **FIT_PARAMETERS)
    contribution = factor.fit_transform(values)
    residual = np.linalg.norm(values - contribution @ factor.components_, axis=1)
    basis_norms = factor.components_.sum(axis=1)
    scaled_weights = contribution * basis_norms
    relative_weights = scaled_weights / np.maximum(scaled_weights.sum(axis=1, keepdims=True), 1e-12)
    records = []
    cutoff = max(0.02, float(np.quantile(residual, 0.95)))
    for row, diff, weights in zip(rows, residual, relative_weights):
        record = {
            "id": row["id"],
            "instrument": row["instrument"],
            "bale": row["bale"],
            "spectral_residual": number(diff),
        }
        record.update({f"weight_{idx}": number(weight) for idx, weight in enumerate(weights, 1)})
        records.append({**record, "review": bool(diff > cutoff)})
    return {
        "metrics": {"relative_error": number(np.linalg.norm(residual) / np.linalg.norm(values))},
        "diagnostics": {"bands": BANDS, "basis": [list(map(number, axis)) for axis in factor.components_], "iterations": factor.n_iter_},
        "records": records,
    }
