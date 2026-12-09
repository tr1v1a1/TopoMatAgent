"""Registered generation inputs and per-site moment inference."""

from arch_v2.assets import RUNTIME

DATA = RUNTIME / "data/stage_a"


def moments(model, cell):
    import numpy as np

    out = model.predict_structure(cell, task="em")
    m = np.asarray(out["m"], dtype=float)
    if m.shape != (len(cell),) or not np.isfinite(m).all():
        raise ValueError("Invalid per-site moment prediction")
    return out, float(abs(m).max())
