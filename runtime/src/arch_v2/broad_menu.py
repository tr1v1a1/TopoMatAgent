"""Materialize distinct, legal children in three operator queues before exposing a bounded menu."""

from pymatgen.core import Species

from . import operators as op
from .element_tiers import DEFAULT_TIER, get_tier

QUOTA = {"wyckoff_orbit": 10, "co_substitution": 8, "single_site": 6}


def apply(parent, action, groups=None, element_tier=DEFAULT_TIER):
    if action["operation"] != "single_site":
        return op.apply(parent, action, groups, element_tier)
    edits = action["edits"]
    if len(edits) != 1 or len(edits[0]["sites"]) != 1:
        raise ValueError("Invalid single site")
    e = edits[0]
    i = e["sites"][0]
    tier = get_tier(element_tier)
    if (
        not 0 <= i < len(parent)
        or parent[i].specie.symbol != e["from"]
        or e["to"] not in tier.substitutions.get(e["from"], ())
    ):
        raise ValueError("Invalid single-site species")
    cell = parent.copy()
    specie = parent[i].specie
    new = (
        Species(e["to"], specie.oxi_state) if hasattr(specie, "oxi_state") else e["to"]
    )
    cell.replace(i, new, properties=parent[i].properties)
    cell = op.wrapped(cell)
    if not op.legal(cell, element_tier):
        raise ValueError("Invalid single-site geometry")
    return cell


def single_actions(cell, groups, tier):
    for sites in sorted(groups, key=lambda g: -len(g)):
        i = sites[0]
        old = cell[i].specie.symbol
        for new in get_tier(tier).substitutions.get(old, ()):
            yield dict(
                operation="single_site",
                edits=[dict(sites=[i], **{"from": old, "to": new})],
            )
