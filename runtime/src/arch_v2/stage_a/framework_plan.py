"""First-fit committed indexes and a separate ledger for pre-request framework reservations."""

import hashlib
from collections import Counter, defaultdict
from dataclasses import dataclass

import numpy as np
from arch_v2.assets import analyzer
from pymatgen.core import Structure

from .physical_gates import FRAMEWORK_CAP, AnonymousFrameworkTracker


def geometry_key(cell):
    digest = hashlib.sha256()
    digest.update(cell.lattice.matrix.astype("<f8").tobytes())
    digest.update(np.mod(cell.frac_coords, 1.0).astype("<f8").tobytes())
    return digest.digest()


class IndexedTracker(AnonymousFrameworkTracker):
    def __init__(self, primitives):
        super().__init__()
        self.structures = primitives
        self.checked = {}

    def primitive(self, key, cell):
        if key not in self.structures:
            erased = Structure(
                cell.lattice, ["Si"] * len(cell), cell.frac_coords, to_unit_cell=True
            )
            prim = analyzer(erased).get_primitive_standard_structure()
            try:
                prim = prim.get_reduced_structure("niggli")
            except (ValueError, RuntimeError, np.linalg.LinAlgError):
                prim = prim.copy()
            self.structures[key] = prim
        return self.structures[key]

    def lookup(self, key, prim, insert=False):
        if key in self.membership:
            return self.membership[key]
        bucket = self.reps[len(prim)]
        for ident, other in bucket[self.checked.get(key, 0) :]:
            if self.matcher.fit(prim, other):
                self.membership[key] = ident
                return ident
        self.checked[key] = len(bucket)
        if insert:
            bucket.append((key, prim))
            self.membership[key] = key
            return key

    def identify(self, cell, insert=False):
        key = geometry_key(cell)
        return self.lookup(key, self.primitive(key, cell), insert)

    def fork(self):
        copy = IndexedTracker(self.structures)
        copy.reps = defaultdict(list, {n: rows.copy() for n, rows in self.reps.items()})
        copy.membership = self.membership.copy()
        copy.checked = self.checked.copy()
        copy.counts = self.counts.copy()
        return copy


@dataclass
class Ticket:
    parent_key: bytes
    groups: tuple
    remaining: int


class Reservations:
    def __init__(self, trackers):
        self.trackers = trackers
        self.counts = Counter()
        self.temporary = {}
        self.temp_lookup = {}

    def inspect(self, key, prim):
        committed_ids = [t.lookup(key, prim) for t in self.trackers]
        groups = [(i, k) for i, k in enumerate(committed_ids) if k is not None]
        committed = max((self.trackers[i].counts[k] for i, k in groups), default=0)
        if committed >= FRAMEWORK_CAP:
            return committed, 0, tuple(groups)
        if committed_ids[0] is None:
            if key not in self.temp_lookup:
                self.temp_lookup[key] = next(
                    (
                        k
                        for k, p in self.temporary.items()
                        if len(p) == len(prim)
                        and (k == key or self.trackers[0].matcher.fit(prim, p))
                    ),
                    key,
                )
            groups.insert(0, (0, self.temp_lookup[key]))
        used = max(self.trackers[i].counts[k] + self.counts[i, k] for i, k in groups)
        return committed, FRAMEWORK_CAP - used, tuple(groups)

    def reserve(self, key, prim, room):
        committed, available, groups = self.inspect(key, prim)
        if not 0 < room <= available:
            raise ValueError("Reservation exceeds available quota")
        if self.trackers[0].lookup(key, prim) is None and groups[0][1] == key:
            if key not in self.temporary:
                self.temporary[key] = prim
                self.temp_lookup.clear()
        for g in groups:
            self.counts[g] += room
        return Ticket(key, groups, room)

    def refund(self, ticket, n):
        if not 0 <= n <= ticket.remaining or any(
            self.counts[g] < n for g in ticket.groups
        ):
            raise ValueError("Refund exceeds ticket or group allocation")
        ticket.remaining -= n
        for group in ticket.groups:
            self.counts[group] -= n
            if self.counts[group] == 0 and group[0] == 0:
                if self.temporary.pop(group[1], None) is not None:
                    self.temp_lookup.clear()
