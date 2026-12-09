"""Bounded continuation of the frozen geometric action ordering."""

from arch_v2.menus import (
    TIER2,
    LazyMenuAndBucketMatcher,
    broad_menu,
    descriptor,
    operators,
    stamp,
    structure_digest,
    weighted_round_robin,
)

MAX_EDITS = 300


PAGE_SIZE = 24


def expanded_menu(parent, node, formulas, seen, stats):
    orbits = operators.orbits(parent)
    by_op = (
        operators.WyckoffOrbitSubstitutionOperator().actions(parent, orbits, TIER2),
        operators.CoSubstitutionOperator().actions(parent, orbits, TIER2),
        broad_menu.single_actions(parent, orbits, TIER2),
    )
    z = sum(site.specie.Z for site in parent) / len(parent)
    peers = LazyMenuAndBucketMatcher()
    spent = set(node["spent"])

    def legal_actions(source):
        scored = []
        for i, action in enumerate(source):
            if (
                len(action["edits"]) + node["substitutions"] <= 4
                and stamp(action) not in spent
            ):
                score, features = descriptor(action, len(parent), z)
                scored.append((score, i, action, features))
        for score, _, action, features in sorted(scored, key=lambda x: x[:2]):
            try:
                child = broad_menu.apply(parent, action, orbits, TIER2)
            except ValueError:
                stats["geometry_invalid"] += 1
                continue
            if child.composition.reduced_formula in formulas:
                stats["reject_reference_composition"] += 1
                continue
            if seen.matches(child, first_only=True) or peers.matches(
                child, first_only=True
            ):
                stats["reject_seen_structure"] += 1
                continue
            key = structure_digest(child.as_dict())
            peers.add(key, child)
            yield dict(
                action=action, chem_features=features, chem_score=score, edited_hash=key
            ), child

    qs = {
        k: legal_actions(source)
        for k, source in zip(broad_menu.QUOTA, by_op, strict=True)
    }
    return weighted_round_robin(
        qs, dict(wyckoff_orbit=15, co_substitution=12, single_site=9), MAX_EDITS
    )
