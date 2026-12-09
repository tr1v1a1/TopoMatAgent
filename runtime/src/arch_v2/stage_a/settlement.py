"""Audit official V5 and the separate joint-hull, low-moment and anonymous-framework results."""

import json
from collections import Counter
from pathlib import Path

from arch_v2.assets import RUNTIME, analyzer
from arch_v2.assets import digest as sha
from arch_v2.assets import read
from arch_v2.assets import save as write
from arch_v2.element_tiers import BAN
from arch_v2.stage_a.common import moments
from arch_v2.stage_a.intake import reference_scope
from physical_eval import load_model
from pymatgen.core import Structure
from scan_terminal import target_metrics
from structure_utils import structure_digest

from .diagnostics import frameworks, lineage, register_lineages
from .funnel import lp_distance, pressure_funnels
from .gap_head import batch_score
from .physical_gates import AnonymousFrameworkTracker, DynamicJointHull, composition_key

EPS = 1e-7


RECOVERED = {"V", "Fe", "Co", "Ni"}


def material_tier(label, gap, balanced, anion, odd):
    if label == "TI_or_TCI" and odd:
        return "filling_inconsistent_TI"
    if odd and label == "TSM":
        return "metal_or_semimetal"
    if label == "trivial":
        return "trivial"
    if (label == "TI_or_TCI" and (balanced or gap >= 0.50 or anion)) or (
        label == "TSM" and gap >= 0.50
    ):
        return "gap_potential"
    return "metal_or_semimetal"


def layer(rows):
    formulas = lambda v: len({r["formula"] for r in v})

    def count(v):
        return dict(
            structures=len(v),
            formulas=formulas(v),
            frameworks=len({r["framework"] for r in v}),
            recovered_3d=sum(r["has_recovered_3d"] for r in v),
            physical_tiers=dict(Counter(r["physical_tier"] for r in v)),
        )

    low = [r for r in rows if r["low_moment"]]
    hull = [r for r in rows if r["self_hull_eV_atom"] <= EPS]
    joint = [r for r in hull if r["low_moment"]]
    return dict(
        all=count(rows),
        low_moment=count(low),
        self_hull=count(hull),
        self_hull_low_moment=count(joint),
    )


def electronic_subtiers(rows):
    names = (
        "valence_balanced_and_gap_prob_ge_050",
        "valence_balanced_only",
        "gap_prob_ge_050_only",
        "typical_anion_only_narrow_gap_pool",
        "intermetallic_metal_or_semimetal",
    )
    counts = dict.fromkeys(names, 0)
    for r in rows:
        if r["primitive_Z"] % 2:
            counts["odd_filling_metal_or_semimetal"] = (
                counts.get("odd_filling_metal_or_semimetal", 0) + 1
            )
            continue
        balanced = r["valence_balanced"]
        gapped = r["gapped_prob"] >= 0.50
        idx = (
            0
            if balanced and gapped
            else 1 if balanced else 2 if gapped else 3 if r["typical_anion"] else 4
        )
        counts[names[idx]] += 1
    assert sum(counts.values()) == len(rows)
    return counts


def terminal_rows(es, mapping, grades, dual, eligible, reference):
    ids = set(eligible["target_ids"])
    model = load_model("cpu")[0]
    tracker = AnonymousFrameworkTracker()
    mp = DynamicJointHull()
    joint = DynamicJointHull()
    cells = []
    rows = []
    comps = []
    known, reference_rows = reference_scope(reference)
    for e, g, v, m in zip(es, grades, dual, mapping, strict=True):
        cid = e["candidate_id"]
        assert cid == g["id"] == v["id"] == m["candidate_id"]
        raw = read(e["final"]["json"])
        assert (
            structure_digest(raw)
            == e["final"]["sha256"]
            == v["final_sha256"]
            == g["final_sha256"]
        )
        assert (
            e["official_valid"]
            and e["reference_novelty"]["reference_rows"] == reference_rows > 0
        )
        cell = Structure.from_dict(raw)
        key = composition_key(cell)
        energy = float(e["original_energy_eV_per_atom"])
        assert (
            not set(cell.symbol_set) & BAN
            and cell.composition.reduced_formula not in known
        )
        cells.append(cell)
        joint.add(key, energy)
        comps.append(key)
        mu = None
        try:
            _, mu = moments(model, cell)
        except (ValueError, RuntimeError, FloatingPointError):
            pass
        prob, common, broad, anion = batch_score([cell])[0]
        prim = analyzer(cell).get_primitive_standard_structure()
        z = int(sum(s.specie.Z for s in prim))
        assert prim.is_ordered
        label = e["topology"]["predicted_class"]
        invest = (
            cid in ids
            and e["official_hull_eV_per_atom"] <= -0.025
            and e["science"]["atomic_fmax_eV_per_A"] <= 0.05
            and all(
                v[k]["predicted_class"] in ("TI_or_TCI", "TSM")
                for k in ("primitive", "conventional")
            )
            and 1 - v["conventional"]["probabilities"]["trivial"] >= 0.80
        )
        assert invest == g["invest"] and (cid in ids) == e["target_hit"]
        rows.append(
            dict(
                id=cid,
                root=e["root_id"],
                final_sha256=e["final"]["sha256"],
                formula=cell.composition.reduced_formula,
                framework=tracker.add(cell),
                strict=cid in ids,
                ordinary=e["official_hit"],
                invest=invest,
                saved_class=label,
                dual_ti_invest=invest
                and all(
                    v[k]["predicted_class"] == "TI_or_TCI"
                    for k in ("primitive", "conventional")
                ),
                max_site_muB=mu,
                low_moment=mu is not None and mu < 0.10,
                has_recovered_3d=bool(set(cell.symbol_set) & RECOVERED),
                gapped_prob=prob,
                valence_balanced=common,
                broad_balance=broad,
                typical_anion=anion,
                primitive_Z=z,
                physical_tier=material_tier(label, prob, common, anion, z % 2),
                energy_per_atom=energy,
                mp_Ed=e["official_hull_eV_per_atom"],
            )
        )
    errors = []
    for r, key in zip(rows, comps, strict=True):
        signed = lp_distance(joint, key, r["energy_per_atom"])
        dj = joint.distance(key, r["energy_per_atom"])
        dm = lp_distance(mp, key, r["energy_per_atom"])
        errors.append(max(abs(signed - dj), abs(dm - r["mp_Ed"])))
        assert (
            signed >= -EPS and abs(signed - dj) < 1e-5 and abs(dm - r["mp_Ed"]) <= 0.002
        )
        r["self_hull_eV_atom"] = max(0.0, signed)
    return cells, rows, errors


def settle(run):
    root = Path(run).resolve()
    contract = read(root / "contract.json")
    expected = contract["limits"]["target_exports"]
    reference = Path(contract["reference"])
    if sha(reference) != contract["hashes"]["reference"]:
        raise ValueError("Novelty reference changed during this run")
    result = read(root / "result.json")
    n = result["total_structures"]
    if not (
        result["settled"]
        and result["completed"]
        and n == expected == result["target_exports"]
    ):
        raise ValueError("Frozen delivery target incomplete")
    term = root / "terminal_batch"
    es = read(term / "target_metrics.json")["entries"]
    mapping = read(term / "mapping.json")
    grades = read(term / "investment_report.json")["rows"]
    dual = read(term / "dual_cells.json")
    assert (
        sha(root / "input.json") == sha(term / "inputs.json") == result["input_sha256"]
        and len(es) == n
    )
    phase = read(term / "phase_verification.json")
    assert phase["full_entries"] == 154718 and phase["count"] == n
    ledger = read(root / "dynamic_hull_entries.json")["entries"]
    assert [r["id"] for r in ledger] == [e["candidate_id"] for e in es]
    eligible, _ = target_metrics(
        es, mapping, read(RUNTIME / "configs/structure_rules.json")
    )
    assert all(
        eligible[k] == result[k] for k in ("Y_S", "Y_T", "TSM", "TI_or_TCI", "unknown")
    )
    cells, rows, errors = terminal_rows(
        es, mapping, grades, dual, eligible, reference
    )
    strict = [r for r in rows if r["strict"]]
    invest = [r for r in rows if r["invest"]]
    official = dict(
        healthy=n,
        raw=result["raw"],
        formal=result["formal"],
        Y_S=result["Y_S"],
        Y_T=len(strict),
        TSM=sum(r["saved_class"] == "TSM" for r in strict),
        TI_or_TCI=sum(r["saved_class"] == "TI_or_TCI" for r in strict),
        Y_T_invest=len(invest),
        dual_TI_invest=sum(r["dual_ti_invest"] for r in rows),
        wall_seconds=result["wall_seconds"],
        seconds_per_healthy=result["wall_seconds"] / n,
        calls=result["calls"],
        tokens=result["tokens"],
    )
    assert official["Y_T_invest"] == result["Y_T_invest"]
    compliant = [r for r in rows if r["physical_tier"] != "filling_inconsistent_TI"]
    academic = {
        k: layer(v)
        for k, v in (
            ("exports", compliant),
            ("strict", [r for r in compliant if r["strict"]]),
            ("investment", [r for r in compliant if r["invest"]]),
        )
    }
    cohort = [
        r
        for r in compliant
        if r["strict"] and r["low_moment"] and r["self_hull_eV_atom"] <= EPS
    ]
    frozen = read(root / "terminal_framework_gate.json")
    scans = [
        v["lineage"]
        for f in sorted(root.glob("batch_*/menu_prescreen.json"))
        for v in read(f)["scores"].values()
    ]
    attempts = [
        json.loads(line)
        for line in (root / "candidates.jsonl").read_text().splitlines()
    ]
    lineage_summary = register_lineages(
        root,
        dict(
            static=scans,
            formal_raw=[r["prescreen"]["lineage"] for r in attempts],
            terminal=[lineage(c) for c in cells],
        ),
    )
    agree = sum(
        v["primitive"]["predicted_class"] == v["conventional"]["predicted_class"]
        for v in dual
    )
    breakdown = {
        s: {
            k: sum(s in c.symbol_set and ok for c, ok in zip(cells, mask, strict=True))
            for k, mask in (
                ("exports", [True] * n),
                ("low_moment", [r["low_moment"] for r in rows]),
                ("strict_joint_low", [r in cohort for r in rows]),
            )
        }
        for s in sorted(RECOVERED)
    }
    stats = Counter()
    for f in root.glob("batch_*/waterfree.json"):
        stats.update(read(f)["stats"])
    unresolved = sum(r["max_site_muB"] is None for r in rows)
    report = dict(
        official=official,
        academic=academic,
        frameworks=frameworks(cells),
        unresolved_final_moments=unresolved,
        release_eligible=bool(
            result["release_eligible"]
            and frozen["release_eligible"]
            and unresolved == 0
        ),
        pressures=pressure_funnels(rows, cells),
        electronic_subtiers_on_strict_joint_low_moment=electronic_subtiers(cohort),
        dual_view=dict(agree=agree, total=n, rate=agree / n),
        recovered_elements=breakdown,
        lineage_overlap=lineage_summary,
        admission_stats=dict(stats),
        attempts=dict(Counter(r["admission"] for r in attempts)),
        LP_max_error=max(errors),
        batches=result["batches"],
        terminal_gate=frozen,
    )
    if report["frameworks"]["frozen"]["maximum"] != frozen["max_exports"]:
        raise ValueError("Terminal framework replay mismatch")
    write(root / "waterfree_candidate_audit.json", rows)
    write(root / "waterfree_summary.json", report)
    return report
