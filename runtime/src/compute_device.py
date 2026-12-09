"""Select the scientific compute device requested by the caller."""

import os
import sys


def compute_device(requested=None):
    import torch

    device = requested or os.environ.get("DEVICE")
    if not device:
        return (
            "cuda" if sys.platform != "darwin" and torch.cuda.is_available() else "cpu"
        )
    if device not in ("cpu", "cuda"):
        raise ValueError("DEVICE must be cpu or cuda")
    if device == "cuda" and not torch.cuda.is_available():
        raise RuntimeError("DEVICE=cuda requested but CUDA is unavailable")
    return device
