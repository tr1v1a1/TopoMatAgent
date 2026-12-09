"""Allocate the registered frontier and settle ordered, quota-bound candidate batches."""

import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

from arch_v2 import campaign_state as state_io
from arch_v2 import menus
from arch_v2.assets import read, save
from arch_v2.ballots import COUNTERS, RESERVE, Budget, prepare_ballot
from arch_v2.campaign_state import LateBloomerGuard, investment_priority
from arch_v2.invest import warm_investment
from arch_v2.menus import physical_protection
from pymatgen.core import Structure
from structure_utils import fingerprint, structure_digest

from .menu_pages import PAGE_SIZE, expanded_menu
from .physical_gates import FRAMEWORK_CAP


class FastMenuController:
    def __init__(self, state, seeds, seen, formulas, gates):
        self.g = state
        self.profiles = {
            s["id"]: dict(s, substitutable_orbits=s["orbits"]) for s in seeds
        }
        self.scheduler = SimpleNamespace(
            invest_hits={r["candidate_id"]: r["invest"] for r in state["target_rows"]}
        )
        self.guard = LateBloomerGuard()
        self.probes = Counter(state["probes"])
        self.seen = seen
        self.protection = physical_protection(state)
        self.reserved = Counter()

        self.formulas = formulas
        self.busy = set()
        self.stats = Counter()
        self.gates = gates
        self.expanded = {}
        self.by_root = {}
        for node in state["nodes"]:
            self.by_root.setdefault(node["root"], []).append(node)

    def allowance(self, state, requested):
        root = state["root_id"]
        return max(
            0, min(requested, self.protection[root]["available"] - self.reserved[root])
        )

    def fair_choose(self, states, cursor, archive, events, scores, kind):
        """给未命中且有潜力的根一次续探，其余机会沿公平/已发布收益排序。"""
        hits = self.g["joint_hits"]
        positive = {self.profiles[k]["prototype"] for k, v in hits.items() if v}
        unknown = {
            r["root_id"] for r in self.g["target_rows"] if r["target_hit"] is None
        }
        released = {
            d["root_id"]
            for batch in self.g["outer_rounds"]
            for d in batch["allocation"]
            if d["initialization"] and d["attempts"] > 0
        }
        rotated = states[cursor % len(states) :] + states[: cursor % len(states)]

        def priority(state):
            """只读已结算反馈与初始化前可见特征。"""
            k = state["root_id"]
            guarded = (
                k in released
                and k not in unknown
                and self.guard.remaining(
                    self.profiles[k], hits[k], self.probes[k], positive
                )
            )
            score = scores[
                (
                    "same_state_joint"
                    if hits[k] and kind != "fair_rotation"
                    else "ordinary_sun"
                )
            ][k]
            return (-int(bool(guarded)), 0 if kind == "fair_rotation" else -score)

        for state in sorted(rotated, key=priority):
            guarded = priority(state)[0] < 0
            chosen, _ = self.select_frontier(
                [state], 0, archive, events, prefer_descendant=guarded
            )
            if chosen:
                if guarded:
                    self.probes[state["root_id"]] += 1
                return (
                    chosen,
                    states.index(state) + 1,
                    dict(
                        selection_rule="v2_late_probe" if guarded else "v2_" + kind,
                        fair_counterfactual_root=None,
                    ),
                )
        return (
            None,
            cursor,
            dict(selection_rule="v2_exhausted", fair_counterfactual_root=None),
        )

    def choose(self, states, cursor, archive, events, scores, kind):
        batches = self.g["outer_rounds"]
        published = {
            a["root_id"] for b in batches for a in b["allocation"] if a["candidate_ids"]
        }
        if not published:
            return None, cursor, dict(selection_rule="no_published_root")
        # Preserve the full-pool cursor while rotating within eligible published roots.
        rotated = states[cursor % len(states) :] + states[: cursor % len(states)]
        active = [s for s in rotated if s["root_id"] in published]
        if kind == "fair_rotation" and self.g.get("tier2_fair_slot", True):
            choice, _, why = self.fair_choose(active, 0, archive, events, scores, kind)
            return choice, states.index(choice[0]) + 1 if choice else cursor, why
        book = batches[-1]["book_after"]
        inv = Counter()
        ti = Counter()
        released_ids = {
            k: a["root_id"]
            for b in batches
            for a in b["allocation"]
            for k in a["candidate_ids"]
        }
        for r in self.g["target_rows"]:
            key = r["candidate_id"]
            root = r["root_id"]
            if key not in released_ids:
                continue
            if released_ids[key] != root:
                raise ValueError("Released outcome/root mismatch")
            inv[root] += int(self.scheduler.invest_hits.get(key) is True)
            ti[root] += int(
                r["target_hit"] is True
                and (r.get("topology") or {}).get("predicted_class") == "TI_or_TCI"
            )
        values = {
            k: investment_priority(book[k]["attempts"], inv[k], ti[k])
            for k in published
        }
        for s in sorted(active, key=lambda s: -values[s["root_id"]]):
            choice, _ = self.select_frontier([s], 0, archive, events)
            if choice:
                return (
                    choice,
                    states.index(s) + 1,
                    dict(
                        selection_rule="released_investment",
                        fair_counterfactual_root=None,
                        attempts_released=book[s["root_id"]]["attempts"],
                        invest_released=inv[s["root_id"]],
                        ti_released=ti[s["root_id"]],
                    ),
                )
        return None, cursor, dict(selection_rule="tier2_exhausted")

    def select_frontier(self, states, cursor, archive, events, prefer_descendant=False):
        for root in states:
            if not self.allowance(root, 1):
                continue
            nodes = [
                n
                for n in self.by_root[root["root_id"]]
                if n["depth"] < 3 and not n["retired"] and n["id"] not in self.busy
            ]
            nodes.sort(
                key=lambda n: (
                    prefer_descendant and n["depth"] == 0,
                    n["energy"],
                    len(n["spent"]),
                    n["ordinal"],
                )
            )
            for node in nodes:
                key, prim, parent = self.gates.parent(node)
                committed, available, _ = self.gates.planning.inspect(key, prim)
                if committed >= FRAMEWORK_CAP:
                    node["retired"] = True
                    self.gates.stats["retired_parent_framework_full"] += 1
                    continue
                if self.gates.retire_relaxed(node["id"]):
                    if not node.get("relaxed_deferred"):
                        node["relaxed_deferred"] = True
                        self.gates.stats["deferred_relaxed_parent"] += 1
                    continue
                if node.get("fast_menu_exhausted"):
                    continue
                if available <= 0:
                    self.gates.stats["deferred_same_batch_framework_full"] += 1
                    pending = self.g.setdefault("pending_intake", [])
                    if (
                        node["depth"] == 0
                        and node["ordinal"] == self.g["intake"] - 1
                        and node["root"] not in pending
                    ):
                        pending.append(node["root"])
                    continue
                menu = menus.geometric_menu(
                    parent, node, self.formulas, self.seen, self.stats
                )
                if menu:
                    return (root, node, menu), cursor + 1
                node["retired"] = True
                self.stats["retired_geometry_empty"] += 1
        return None, cursor

    def revisit(self):
        # Root intake, root protection, depth, and committed/reserved quotas still apply.
        ordered = sorted(
            self.g["nodes"],
            key=lambda n: (n.get("last_revisit_batch", -1), n["ordinal"]),
        )
        for node in ordered:
            ident = node["id"]
            if node["retired"] or ident in self.busy or node["depth"] >= 3:
                continue
            if not (node.get("relaxed_deferred") or node.get("fast_menu_exhausted")):
                continue
            root = {"root_id": node["root"]}
            if not self.allowance(root, 1):
                continue
            key, prim, parent = self.gates.parent(node)
            committed, available, _ = self.gates.planning.inspect(key, prim)
            if committed >= FRAMEWORK_CAP:
                node["retired"] = True
                self.gates.stats["retired_parent_framework_full"] += 1
                continue
            if not available:
                continue
            if ident not in self.expanded:
                self.expanded[ident] = expanded_menu(
                    parent, node, self.formulas, self.seen, self.stats
                )
            seen = set(node.get("screened_hashes", ()))
            pending = set(node.get("pending_hashes", ()))
            raw = self.expanded[ident]
            page = [pair for pair in raw if pair[0]["edited_hash"] not in seen][
                :PAGE_SIZE
            ]
            if not page:
                page = [pair for pair in raw if pair[0]["edited_hash"] in pending][
                    :PAGE_SIZE
                ]
            if page:
                return (root, node, page), "frontier_revisit"
            node["retired"] = True
            self.stats["retired_after_continuation"] += 1
        return None, "exhausted"

    def record_page(self, plan):
        node = plan["node"]
        hashes = {a["edited_hash"] for a, _ in plan["raw"]}
        seen = set(node.get("screened_hashes", ()))
        node["screened_hashes"] = sorted(seen | hashes)
        pending = set(node.get("pending_hashes", ())) - hashes
        pending.update(a["edited_hash"] for a, _ in plan["catalog"])
        node["pending_hashes"] = sorted(pending)
        if plan["rule"] == "frontier_revisit":
            node["last_revisit_batch"] = self.g["batch"] + 1
        else:
            node["fast_menu_exhausted"] = True


def plan_slots(s, seeds, ctl, cache, pool, limits, capacity):
    missing = list(range(capacity))
    plans = {}
    raw_room = min(limits.raw_limit - s["raw"], limits.formal_limit - s["formal"])
    revisit = False
    while missing and raw_room > 0:
        provisional = {}
        for slot in missing:
            choice, rule = (
                ctl.revisit() if revisit else state_io.choose_slot(s, seeds, ctl, slot)
            )
            if not choice:
                continue
            root, node, raw = choice
            key, prim, _ = ctl.gates.parent(node)
            _, available, _ = ctl.gates.planning.inspect(key, prim)
            room = min(1 if revisit else 4, ctl.allowance(root, 4), raw_room, available)
            if not room:
                break
            ctl.reserved[node["root"]] += room
            ticket = ctl.gates.planning.reserve(key, prim, room)
            raw_room -= room
            ctl.busy.add(node["id"])
            provisional[slot] = dict(
                root=root, node=node, raw=raw, rule=rule, room=room, ticket=ticket
            )
        if not provisional:
            if not plans and not revisit:
                revisit = True
                continue
            break
        menus.prefilter(provisional, cache, pool, ctl.stats, ctl.gates)
        refill = []
        for slot, p in provisional.items():
            n = min(p["room"], len(p["catalog"]))
            if revisit or not n:
                ctl.record_page(p)
            if n:
                p["count"] = n
                plans[slot] = p
            else:
                ctl.busy.discard(p["node"]["id"])
                ctl.stats[
                    "empty_continuation_page" if revisit else "empty_fast_page"
                ] += 1
                refill.append(slot)
            released = p["room"] - n
            ctl.reserved[p["node"]["root"]] -= released
            ctl.gates.planning.refund(p["ticket"], released)
            raw_room += released
        missing = sorted(set(refill) | {i for i in missing if i not in provisional})
    return plans


def run_batch(
    run, s, seeds, bank, cache, formulas, seen, pool, limits, key, config, gates, ballot
):
    gates.begin(run, s)
    batch = s["batch"] + 1
    folder = run / f"batch_{batch:04d}"
    folder.mkdir(exist_ok=True)
    tick = time.monotonic()
    ctl = FastMenuController(s, seeds, seen, formulas, gates)
    capacity = min(
        limits.batch_decisions,
        limits.calls - s["calls"],
        (limits.tokens - s["token_upper"]) // RESERVE,
    )
    previous_keys = set(cache)
    plans = plan_slots(s, seeds, ctl, cache, pool, limits, capacity)
    if not plans:
        save(
            folder / "unissued_frontier.json",
            dict(menu_prescreen_stats=dict(ctl.stats), calls=0),
        )
        return False
    s["menu_prescreen_stats"] = dict(
        Counter(s.get("menu_prescreen_stats", {})) + ctl.stats
    )
    save(
        folder / "menu_prescreen.json",
        dict(
            stats=dict(ctl.stats),
            scores={k: cache[k] for k in sorted(cache.keys() - previous_keys)},
        ),
    )
    menu_sec = time.monotonic() - tick
    ballots = {}
    budget = Budget(s, limits, folder)
    for slot, p in sorted(plans.items()):
        prompt, rank = menus.prompt_for(p, bank, s)
        destination = folder / f"decision_{slot:02d}"
        body, ids = prepare_ballot(destination, prompt, p["catalog"], rank, config)
        ballots[slot] = (body, ids, rank, destination, config, key, budget)
    tick = time.monotonic()
    with ThreadPoolExecutor(max_workers=8) as threads:
        pending = {
            slot: threads.submit(ballot, *args) for slot, args in ballots.items()
        }
        replies = {slot: future.result() for slot, future in pending.items()}
    http_sec = time.monotonic() - tick
    allocation, jobs = [], []
    for slot, reply in replies.items():
        p = plans[slot]
        n = p["node"]
        for k in COUNTERS:
            s[k] += reply[k]
        s["transport_retries"] = s.get("transport_retries", 0) + reply["retries"]
        catalog = {a["action_id"]: (a, c) for a, c in p["catalog"]}
        ids, collisions = [], []
        for rank, label in enumerate(reply["ids"]):
            if len(ids) >= p["count"]:
                break
            a, cell = catalog[label]
            action_stamp = state_io.stamp(a["action"])
            if action_stamp in n["spent"]:
                raise ValueError("Repeated attempted action")
            n["spent"].append(action_stamp)
            if a["edited_hash"] in n.get("pending_hashes", ()):
                n["pending_hashes"].remove(a["edited_hash"])
            if seen.matches(cell, first_only=True):
                collisions.append(label)
                continue
            if not gates.claim(cell, p["ticket"]):
                continue
            cid = f"D{s['raw']+1:06d}"
            s["raw"] += 1
            s["formal"] += 1
            s["book"][n["root"]]["attempts"] += 1
            ids.append(cid)
            seen.add(cid, cell)
            work = folder / cid
            work.mkdir(exist_ok=True)
            parent = Structure.from_dict(read(Path(n["path"])))
            screen = dict(a["physics"], id=cid, remember=True)
            row = dict(
                candidate_id=cid,
                root_id=n["root"],
                parent_id=n["id"],
                parent_hash=fingerprint(parent),
                depth=n["depth"] + 1,
                action_id=label,
                action=a["action"],
                formal=True,
                decision=slot,
                rank_idx=rank,
                batch=batch,
                edited_sha256=fingerprint(cell),
                menu_structure_sha256=a["edited_hash"],
                raw_path=str(work / "raw.json"),
                substitutions=n["substitutions"] + len(a["action"]["edits"]),
                entered_prescreen=True,
                prescreen=screen,
            )
            save(work / "raw.json", cell.as_dict())
            save(work / "prescreen.json", screen)
            jobs.append(dict(row=row, folder=str(work)))
        if (
            not ids
            and p["rule"] == "root_intake"
            and n["root"] not in s["pending_intake"]
        ):
            s["pending_intake"].append(n["root"])
        allocation.append(
            dict(
                root_id=n["root"],
                parent=n["id"],
                decision=slot,
                rule=p["rule"],
                initialization=p["rule"] == "root_intake",
                attempts=len(ids),
                candidate_ids=ids,
                formal_ids=ids,
                requested=p["count"],
                returned=len(reply["ids"]),
                same_batch_collisions=collisions,
                ballot_status=reply["status"],
            )
        )
    if (
        s["calls"] != budget.calls
        or s["token_upper"] != budget.upper
        or s["calls"] > limits.calls
        or s["token_upper"] > limits.tokens
        or s["formal"] > limits.formal_limit
        or s["raw"] > limits.raw_limit
    ):
        raise ValueError("Concurrent budget or ordered formal reservations disagree")
    tick = time.monotonic()
    rows = []
    for job, out in zip(jobs, pool.map("candidate", jobs), strict=True):
        if "failure" in out:
            folder_c = Path(job["folder"])
            official = folder_c / "official"
            is_v5 = official.is_dir()
            out = dict(
                job["row"],
                status="resource_quarantined",
                failure_stage="v5" if is_v5 else "generation",
                reason=out["failure"],
            )
            if is_v5:
                receipt = dict(
                    status="resource_quarantined",
                    reason=out["reason"],
                    official_timeout=out["reason"] == "wall",
                )
                save(official / "outcome.json", receipt)
                out.update(
                    official_path=str(official / "outcome.json"),
                    input_path=str(folder_c / "input.json"),
                    input_sha256=structure_digest(read(folder_c / "input.json")),
                )
            save(folder_c / "process.json", out)
        rows.append(out)
    physical_sec = time.monotonic() - tick
    first_new = len(s["nodes"])
    gates.current_parents = {r["candidate_id"]: r["parent_id"] for r in rows}
    state_io.settle(
        s,
        rows,
        limits.target_exports,
        folder,
        gates.gate_class(s)(s["healthy"]),
        warm_investment,
    )
    failed = {r["candidate_id"] for r in rows if r.get("v5_failure")}
    for a in allocation:
        a["v5_failures"] = [k for k in a["formal_ids"] if k in failed]
    for node in s["nodes"][first_new:]:
        seen.add(node["id"], Structure.from_dict(read(Path(node["path"]))))
    row_file = folder / "candidates.json"
    save(row_file, rows)
    s["records"].append(str(row_file))
    s["outer_rounds"].append(
        dict(
            allocation=allocation, book_after={k: dict(v) for k, v in s["book"].items()}
        )
    )
    timing = dict(
        menu_prescreen_wall_s=menu_sec,
        http_batch_wall_s=http_sec,
        parallel_relax_v5_wall_s=physical_sec,
    )
    save(folder / "timing.json", timing)
    for k, v in timing.items():
        s.setdefault("timing", {})[k] = s.get("timing", {}).get(k, 0) + v
    s.update(probes=dict(ctl.probes), batch=batch)
    s["waterfree_stats"] = dict(Counter(s.get("waterfree_stats", {})) + gates.stats)
    save(
        folder / "waterfree.json",
        dict(
            stats=dict(gates.stats),
            hull_seconds=gates.hull_seconds,
            committed_siblings=len(s["waterfree_entries"]),
        ),
    )
    state_io.commit(run, s)
    gates.materialize(run, s)
    if any(r["fatal"] for r in replies.values()):
        raise RuntimeError("Service rejected the requested contract; costs committed")
    return True
