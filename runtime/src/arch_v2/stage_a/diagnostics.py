"""Final/input graph validity, parity, lineage and anonymous-framework diagnostics."""

from collections import Counter, defaultdict
from itertools import combinations

import numpy as np
import spglib
from arch_v2 import element_tiers as tiers
from arch_v2.assets import analyzer, read
from arch_v2.assets import save as write
from arch_v2.element_tiers import BAN
from arch_v2.profile import describe
from arch_v2.stage_a.common import DATA
from pymatgen.analysis.structure_matcher import StructureMatcher
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from structure_utils import fingerprint

from .physical_gates import AnonymousFrameworkTracker


def condensed(cell):
    if not 5.0 <= cell.volume / len(cell) <= 50.0:
        return False
    a, b, _, dist = cell.get_neighbor_list(6.0, numerical_tol=0.0)
    if not np.all(np.bincount(a, minlength=len(cell)) > 0):
        return False
    graph = coo_matrix((np.ones(len(a)), (a, b)), shape=(len(cell), len(cell)))
    return connected_components(graph, directed=False, return_labels=False) == 1


def odd(cell):
    return bool(
        sum(s.specie.Z for s in analyzer(cell).get_primitive_standard_structure()) % 2
    )


def lineage(cell):
    row = {}
    describe(cell, row)
    return {k: row[k] for k in ("chemsys", "prototype")}


def register_lineages(run, stages):
    reference = read(DATA / "settlement_holdout_lineages.json")
    summary = {}
    for stage, rows in stages.items():
        out = {"n": len(rows)}
        for k in ("chemsys", "prototype"):
            values = sorted({v[k] for v in rows})
            hits = set(values) & {r[k] for r in reference}
            out[k] = dict(
                values=values,
                overlap=sorted(hits),
                candidate_count=sum(v[k] in hits for v in rows),
                holdout_ids=sorted(r["id"] for r in reference if r[k] in hits),
            )
        summary[stage] = out
    write(run / "generation_lineage.json", summary)
    return {
        k: {f: v[f]["candidate_count"] for f in ("chemsys", "prototype")}
        for k, v in summary.items()
    }


def frameworks(cells):
    nominal = AnonymousFrameworkTracker()
    wide = AnonymousFrameworkTracker()
    wide.matcher = StructureMatcher(
        ltol=0.20,
        stol=0.30,
        angle_tol=5.0,
        primitive_cell=False,
        scale=True,
        attempt_supercell=False,
    )
    wide.structures = nominal.structures
    buckets = defaultdict(list)
    for i, c in enumerate(cells):
        nominal.add(c)
        wide.add(c)
        p = nominal.structures[fingerprint(c)]
        buckets[len(p)].append((i, p))
    parent = list(range(len(cells)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for rows in buckets.values():
        for (i, a), (j, b) in combinations(rows, 2):
            x, y = find(i), find(j)
            if x != y and (nominal.matcher.fit(a, b) or nominal.matcher.fit(b, a)):
                parent[x] = y
    cc = Counter(find(i) for i in range(len(cells)))
    return {
        k: dict(clusters=len(v), maximum=max(v.values(), default=0))
        for k, v in (
            ("frozen", nominal.counts),
            ("components", cc),
            ("wide", wide.counts),
        )
    }


def exchange_pairs():
    tier = tiers.get_tier(tiers.TIER2)
    return sorted(
        {
            tuple(sorted((s, k)))
            for s, group in tier.substitutions.items()
            for k in group
            if s not in BAN and k not in BAN
        }
    )


def mixed_orbits(cell, pairs):
    from pymatgen.core import Element

    nums = np.array(cell.atomic_numbers)
    symbols = set(cell.symbol_set)
    out = []
    for a, b in pairs:
        if not {a, b} <= symbols:
            continue
        i, j = Element(a).Z, Element(b).Z
        data = spglib.get_symmetry_dataset(
            (cell.lattice.matrix, cell.frac_coords, np.where(nums == j, i, nums)),
            symprec=0.1,
            angle_tolerance=5,
        )
        if data is None:
            raise ValueError("Unresolved exchange symmetry")
        eq = data.equivalent_atoms
        if set(eq[nums == i]) & set(eq[nums == j]):
            out.append([a, b])
    return out
