"""勘误方案规划：在待撤候选和必保确认下，为每个校对轮求极小撤销方案。

完整对应沿用校对台定义（``review.matching``）：每条原字幕有一个替代出现，
同一替代出现最多使用一次。撤销方案是包含极小的——逐项加回任一拟撤确认都会
让该轮失去完整对应。
"""
import sqlite3
from dataclasses import dataclass

from comparison.pairs import CandidateEdge, PairKey, load_pair_set
from correction.storage import withdrawn_edge_keys
from review.history import (
    ConfirmationInstance,
    list_confirmation_instances,
    load_review_round,
)
from review.matching import has_full_matching
from transcript.catalog import get_revision, get_revision_chain

# 规划阶段冲突原因。
CONFLICT_KEEP_EDGE_WITHDRAWN = 'keep_edge_withdrawn'
CONFLICT_KEEP_INCONSISTENT = 'keep_inconsistent'
CONFLICT_NO_MATERIAL_MATCHING = 'no_material_matching'
CONFLICT_KEEP_UNFEASIBLE = 'keep_unfeasible'
CONFLICT_NO_PAIR = 'no_pair'


@dataclass(frozen=True)
class RoundPlan:
    round_id: str
    keep_instances: tuple[ConfirmationInstance, ...]
    revoke_instances: tuple[ConfirmationInstance, ...]

    @property
    def feasible(self) -> bool:
        return True


@dataclass(frozen=True)
class RoundConflict:
    round_id: str
    reason: str


@dataclass(frozen=True)
class CorrectionPreview:
    key: PairKey
    reason: str
    withdrawn_edges: tuple[CandidateEdge, ...]
    material_edges: tuple[CandidateEdge, ...]
    plans: tuple[RoundPlan, ...]
    conflicts: tuple[RoundConflict, ...]
    # 规划时所见的确认实例，批准表单据此绑定具体实例。
    seen_instances: dict[str, tuple[ConfirmationInstance, ...]]

    @property
    def feasible(self) -> bool:
        return not self.conflicts


def list_track_rounds(db: sqlite3.Connection, track: str) -> tuple[str, ...]:
    rows = db.execute(
        'SELECT round_id FROM review_rounds WHERE track = ? ORDER BY round_id', (track,))
    return tuple(row[0] for row in rows)


def _edge_sort_key(edge: CandidateEdge) -> tuple[str, str]:
    return edge.source.cue_id, edge.target.cue_id


def build_preview(
    db: sqlite3.Connection,
    key: PairKey,
    reason: str,
    withdrawn: frozenset[CandidateEdge],
    kept_edges: frozenset[CandidateEdge],
) -> CorrectionPreview:
    """计算预览，不写入任何材料或确认。

    withdrawn/kept 中的边必须属于该版对当前有效候选；kept 与 withdrawn 不相交
    （相交在表单解析阶段拒绝）。
    """
    full_pair = load_pair_set(db, key, include_withdrawn=True)
    if full_pair is None:
        return CorrectionPreview(key, reason, (), (), (),
                                 (RoundConflict('', CONFLICT_NO_PAIR),), {})
    full_edges = set(full_pair.edges)
    withdrawn = frozenset(edge for edge in withdrawn if edge in full_edges)
    kept_edges = frozenset(edge for edge in kept_edges if edge in full_edges)

    already_withdrawn = withdrawn_edge_keys(db, key)
    active_pair = load_pair_set(db, key)
    material_edges = tuple(edge for edge in active_pair.edges if edge not in withdrawn)
    old_revision = get_revision(db, key.track, key.old)
    sources = tuple(cue.ref for cue in old_revision.in_original_order())

    plans = []
    conflicts = []
    seen: dict[str, tuple[ConfirmationInstance, ...]] = {}
    material_ok = has_full_matching(sources, material_edges)
    for round_id in list_track_rounds(db, key.track):
        review_round = load_review_round(db, round_id)
        if review_round is None or review_round.track != key.track:
            continue
        chain = get_revision_chain(db, key.track)
        if not any(rev.revision == key.old for rev in chain):
            continue
        instances = tuple(
            item for item in list_confirmation_instances(db, round_id)
            if item.choice.pair == key
        )
        seen[round_id] = instances
        keep_requested = tuple(
            item for item in instances if item.choice.edge in kept_edges
        )
        keep_set = {item.choice.edge for item in keep_requested}
        if any(_edge_sort_key(item.choice.edge) in already_withdrawn for item in keep_requested):
            conflicts.append(RoundConflict(round_id, CONFLICT_KEEP_EDGE_WITHDRAWN))
            continue
        # 撤去候选后，连不带确认的完整对应也做不到。
        if not material_ok:
            conflicts.append(RoundConflict(round_id, CONFLICT_NO_MATERIAL_MATCHING))
            continue
        keep_edges = tuple(sorted(keep_set, key=_edge_sort_key))
        # 必保项之间先须能共同成立。
        if not has_full_matching(sources, material_edges, keep_edges):
            conflicts.append(RoundConflict(round_id, CONFLICT_KEEP_INCONSISTENT))
            continue
        # 从必保项出发，逐项贪心地保留仍可完整对应的确认；其余确认实例撤销。
        surviving = list(keep_edges)
        surviving_set = set(surviving)
        revoke = []
        for item in sorted(instances, key=lambda item: (
            item.choice.edge.source.cue_id, item.choice.edge.target.cue_id, item.sequence
        )):
            edge = item.choice.edge
            if edge in keep_set:
                continue
            if edge in withdrawn or _edge_sort_key(edge) in already_withdrawn:
                # 候选被撤的确认无法保留，只能随勘误撤销（若仍存在）。
                revoke.append(item)
                continue
            candidate = (*surviving, edge)
            if has_full_matching(sources, material_edges, candidate):
                surviving.append(edge)
                surviving_set.add(edge)
            else:
                revoke.append(item)
        if not has_full_matching(sources, material_edges, surviving):
            conflicts.append(RoundConflict(round_id, CONFLICT_KEEP_UNFEASIBLE))
            continue
        keep_instances = tuple(
            item for item in sorted(instances, key=lambda item: item.sequence)
            if item.choice.edge in surviving_set
        )
        plans.append(RoundPlan(round_id, keep_instances, tuple(revoke)))
    return CorrectionPreview(
        key, reason, tuple(sorted(withdrawn, key=_edge_sort_key)),
        tuple(sorted(material_edges, key=_edge_sort_key)),
        tuple(plans), tuple(conflicts), seen,
    )


def is_minimal(
    sources, material_edges: tuple[CandidateEdge, ...], plan: RoundPlan
) -> bool:
    """核验撤销方案包含极小：加回任一拟撤确认都会失去完整对应。"""
    kept = tuple(item.choice.edge for item in plan.keep_instances)
    if not has_full_matching(sources, material_edges, kept):
        return False
    for item in plan.revoke_instances:
        if has_full_matching(sources, material_edges, (*kept, item.choice.edge)):
            return False
    return True
