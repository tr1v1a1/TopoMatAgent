"""Callable tools for Stage A crystal selection. Energies use eV/atom and moments use μB."""

from inspect import signature

from arch_v2 import element_tiers as tiers
from arch_v2.assets import auxiliary, read
from arch_v2.element_tiers import BAN
from arch_v2.stage_a.common import moments

from . import broad_menu, menus
from .campaign_state import dev_examples, packed_bank
from .invest import investment as grade_investment
from .stage_a.batch_control import FastMenuController
from .stage_a.diagnostics import condensed, odd
from .stage_a.framework_plan import Reservations
from .stage_a.gap_head import batch_score
from .stage_a.menu_pages import expanded_menu
from .stage_a.physical_gates import (
    AnonymousFrameworkTracker,
    DynamicJointHull,
    reject_sibling,
)

TIER_CONTRACT = read(auxiliary("tier_update_task.json"))["element_tier_architecture"][
    "tiers"
]


ALLOWED = frozenset(TIER_CONTRACT[tiers.TIER2]["elements"]) - BAN


def element_domain(cell):
    """Return the elements outside the registered 62-element domain."""
    return sorted(set(cell.symbol_set) - ALLOWED)


def edit(parent, action):
    """Apply a validated single-site, whole-orbit or paired-orbit substitution."""
    if element_domain(parent) or any(e["to"] not in ALLOWED for e in action["edits"]):
        raise ValueError("Substitution leaves the element domain")
    return broad_menu.apply(parent, action, element_tier=tiers.TIER2)


def menu(parent, node, formulas, seen, stats, work, continuation=False):
    """Return ordered (action, structure) pairs, bounded to 36 or 300 proposals."""
    if element_domain(parent):
        raise ValueError("Parent outside the element domain")
    enumerate_actions = expanded_menu if continuation else menus.geometric_menu
    return enumerate_actions(parent, node, formulas, seen, stats)


def precedents(parent, menu):
    """Retrieve up to four operation-matched examples from the registered 152-record bank."""
    records = read(packed_bank())["records"]
    return dev_examples(records, None, parent, menu)


def investment(entries, strict_ids, work):
    """Bind the installed scientific assets before predicting both crystal representations."""
    return grade_investment(entries, strict_ids)


def route(
    cell,
    *,
    tracker=None,
    depth=0,
    max_moment=None,
    label=None,
    mp_ed=None,
    joint_ed=None
):
    """Return the next admissible tool or the first gate that excludes the parent or candidate."""
    if element_domain(cell):
        return "outside_domain"
    if not condensed(cell):
        return "exploded_cell"
    if max_moment is not None and max_moment >= 0.10:
        return "magnetic"
    if label == "TI_or_TCI" and odd(cell):
        return "filling_inconsistent_TI"
    if joint_ed is not None and reject_sibling(mp_ed, joint_ed):
        return "sibling_competition"
    if tracker is not None and tracker.full(cell):
        return "framework_cap"
    if depth >= 3:
        return "depth_limit"
    return "menu"


class ToolRegistry:
    """Dispatch named scientific tools. Describe returns the callable signature and output meaning."""

    tools = {
        "route": (route, "Next action or exclusion reason"),
        "element_domain": (element_domain, "Excluded element symbols"),
        "moments": (
            moments,
            "CHGNet energy/moment prediction and maximum absolute moment",
        ),
        "condensed": (condensed, "Periodic graph connectivity and atomic volume pass"),
        "parity": (odd, "Odd primitive electron count"),
        "gap": (
            batch_score,
            "Per-cell gap probability, narrow/broad valence balance and anion flags",
        ),
        "joint_hull": (
            DynamicJointHull,
            "MP phase index; add committed siblings, query distance",
        ),
        "frameworks": (
            AnonymousFrameworkTracker,
            "Frozen-order anonymous matching and counts",
        ),
        "reservations": (
            Reservations,
            "Inspect, reserve and refund quota across geometry views",
        ),
        "investment": (
            investment,
            "Per-candidate dual-cell topology and investment decisions",
        ),
        "edit": (edit, "Edited structure for the requested operator"),
        "menu": (menu, "Legal ordered proposals in the fast or continuation window"),
        "controller": (
            FastMenuController,
            "Select eligible frontier nodes and revisit deferred parents",
        ),
        "precedents": (
            precedents,
            "Operation-matched prompt examples from the fixed development bank",
        ),
    }

    def describe(self):
        return {
            name: dict(inputs=str(signature(fn)), output=description)
            for name, (fn, description) in self.tools.items()
        }

    def call(self, name, **inputs):
        return self.tools[name][0](**inputs)
