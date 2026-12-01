"""Generate the deterministic synthetic observation batch.

Each bale is scanned repeatedly by one designated instrument, and a subset of
bales is re-scanned by a neighbouring instrument. The cross-instrument scans
are what makes blind validation meaningful: a blind round that only hid the
instrument column but kept those bales would look artificially good.
"""
import numpy as np


BANDS = (940, 1050, 1200, 1450, 1650)
INSTRUMENTS = ("nir-a", "nir-b", "nir-c")
BASE = np.array([27, 38, 51, 62, 41], dtype=float)
CONTRAST = np.array([40, 27, 17, -26, 28], dtype=float)
GAINS = (
    np.ones(5),
    np.array([1.03, 1.0, 0.97, 1.02, 0.99]),
    np.array([0.96, 1.02, 1.04, 0.95, 1.01]),
)
OFFSETS = (0.0, 0.6, -0.5)
BALES = 60
SCANS_PER_BALE = 3
RESCAN_EVERY = 5


def observation(clean, instrument, rng):
    gain = GAINS[instrument]
    offset = OFFSETS[instrument]
    return clean * gain + offset + rng.normal(0, 0.55, 5)


def sample_rows():
    rng = np.random.default_rng(556)
    rows = []

    def emit(clean, instrument, bale):
        values = observation(clean, instrument, rng)
        rows.append({
            "id": f"fiber-c-{len(rows) + 1:03d}",
            "instrument": INSTRUMENTS[instrument],
            "bale": bale,
            **{
                f"nir_{freq}": float(values[index])
                for index, freq in enumerate(BANDS)
            },
        })

    for index in range(BALES):
        primary = index % len(INSTRUMENTS)
        fraction = rng.beta(1.6, 1.8)
        clean = BASE + fraction * CONTRAST
        bale = f"bale-{index + 1:03d}"
        for _ in range(SCANS_PER_BALE):
            emit(clean, primary, bale)
        if index % RESCAN_EVERY == 0:
            emit(clean, (primary + 1) % len(INSTRUMENTS), bale)
    return rows
