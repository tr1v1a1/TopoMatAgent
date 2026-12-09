"""Geometry and resource limits for variable-cell relaxation."""

import math
from contextlib import contextmanager
from unittest.mock import patch

import numpy as np
from ase.data import atomic_numbers, covalent_radii

from .memory_guard import ResourceStop, memory_sample


class Quarantine(ResourceStop):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class InfrastructureError(BaseException):
    pass


def geometry(cell):
    radii = np.asarray(
        [
            max(covalent_radii[atomic_numbers[e.symbol]] for e in site.species)
            for site in cell
        ]
    )
    reach = 6.0
    while True:
        bounds = cell.lattice.reciprocal_lattice_crystallographic.abc
        if (
            math.prod(2 * math.ceil(1 + reach * x) + 1 for x in bounds) * len(cell) ** 2
            > 60_000_000
        ):
            raise Quarantine("memory")
        i, j, _, d = cell.get_neighbor_list(reach)
        if len(d):
            ratio = float(np.min(d / (radii[i] + radii[j])))
            if reach >= ratio * 2 * max(radii):
                break
            reach = max(reach * 1.01, ratio * 2 * max(radii))
        else:
            reach *= 2
    k = np.bincount(i[d <= 3], minlength=len(cell))
    return dict(
        n=len(cell),
        ratio=ratio,
        edges=int(np.count_nonzero(d <= 6)),
        angles=int(np.sum(k * (k - 1))),
    )


@contextmanager
def guard(policy, trace):
    if not 0 < policy["soft_bytes"] < policy["hard_bytes"]:
        raise ValueError("Soft memory limit must be below hard limit")
    from chgnet.graph import CrystalGraphConverter

    original = CrystalGraphConverter.forward

    def forward(self, cell, *args, **kwargs):
        m = memory_sample()
        if max(m.values()) >= policy["soft_bytes"]:
            raise Quarantine("memory")
        g = geometry(cell)
        trace({**g, **m})
        if g["ratio"] < policy["tau"]:
            raise Quarantine("collapse")
        if g["angles"] > policy["angles"] or g["edges"] > policy["edges"]:
            raise Quarantine("memory")
        return original(self, cell, *args, **kwargs)

    with patch.object(CrystalGraphConverter, "forward", forward):
        yield
