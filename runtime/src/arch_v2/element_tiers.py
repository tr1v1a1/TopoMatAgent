"""合同指定的种子与编辑元素域。元素域约束不预测化合物磁序。"""

from dataclasses import dataclass
from functools import lru_cache
from types import MappingProxyType

from .assets import OUT, PPD, RES, RUNTIME, XB, digest, read

TIER2 = "tier2_all_stable_76"


DEFAULT_TIER = TIER2


MAIN_FAMILIES = (
    "Li Na K Rb Cs",
    "Be Mg Ca Sr Ba",
    "Sc Y La Lu",
    "Ti Zr Hf",
    "Zn Cd Hg",
    "B Al Ga In Tl",
    "C Si Ge Sn Pb",
    "N P As Sb Bi",
    "O S Se Te",
    "F Cl Br I",
    "Cu Ag Au",
)


TRANSITION_2 = (
    "V Nb Ta",
    "Cr Mo W",
    "Mn Re",
    "Fe Ru Os",
    "Co Rh Ir",
    "Ni Pd Pt",
    "La Ce Pr Nd Sm Eu Gd Tb Dy Ho Er Tm Yb Lu",
)


@dataclass(frozen=True)
class ElementTier:
    """经官方两份资源核验的只读白名单和替位图。"""

    name: str
    allowed_elements: tuple
    substitutions: MappingProxyType


@lru_cache(maxsize=1)
def resource_coverage():
    """从实际嵌入表及已验哈希的 MP 相图单质参考读取元素，不从 CSV 推断。"""
    from .assets import auxiliary
    from .phase_domain import restricted

    embedding = XB / "assets/ele_emb.json"
    manifest = read(RUNTIME / "resources/manifest.json")["files_sha256"]
    for path in (PPD, embedding):
        if digest(path) != manifest[str(path.relative_to(RES))]:
            raise ValueError(f"Frozen scientific resource changed: {path.name}")
    phase = restricted(auxiliary("phase76.pkl.gz")).ppd_mp
    return frozenset(read(embedding)), frozenset(e.symbol for e in phase.el_refs)


@lru_cache(maxsize=3)
def get_tier(name=DEFAULT_TIER):
    """返回一个已核对合同、元素嵌入和单质相图覆盖的化学域。"""
    if name != TIER2:
        raise ValueError(f"Unknown element tier: {name}")
    families = MAIN_FAMILIES + TRANSITION_2
    neighbors = {"H": set(), "Re": set()}
    for family in families:
        chain = family.split()
        for i, symbol in enumerate(chain):
            group = neighbors.setdefault(symbol, set())
            group.update(chain[max(0, i - 1) : i])
            group.update(chain[i + 1 : i + 2])
    allowed = tuple(sorted(neighbors))
    edits = {s: tuple(sorted(neighbors[s])) for s in allowed}
    spec = read(OUT / "tier_update_task.json")["element_tier_architecture"]["tiers"][
        name
    ]
    emb, phase = resource_coverage()
    if (
        set(allowed) != set(spec["elements"])
        or len(allowed) != spec["element_count"]
        or not set(allowed) <= emb & phase
        or set(edits) != set(allowed)
    ):
        raise ValueError(f"Contract or resource coverage failure for {name}")
    allowed = tuple(symbol for symbol in allowed if symbol not in BAN)
    if len(allowed) != 62:
        raise ValueError("Expected the registered 62-element substitution domain")
    edits = {s: tuple(t for t in edits[s] if t in allowed) for s in allowed}
    return ElementTier(name, allowed, MappingProxyType(edits))


BAN = set("Ce Pr Nd Sm Eu Gd Tb Dy Ho Er Tm Yb Cr Mn".split())
