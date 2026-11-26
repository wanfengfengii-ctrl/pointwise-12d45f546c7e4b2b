"""勘误业务服务：预览与批准。

预览不改变任何有效材料和正式确认。批准时按当前数据库现况重新核对：所批准的
版对、待撤候选、必保确认和逐轮撤销实例仍与编辑所见一致，且每项撤销仍必要，
才在同一写事务内整组落账；否则原账不动，返回新的预览。
"""
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone

from comparison.pairs import CandidateEdge, PairKey, load_pair_set
from correction import planning
from correction.storage import apply_correction
from transcript.catalog import get_revision
from transcript.storage import transaction


class CorrectionRequestError(ValueError):
    """表单引用了不存在或已撤除的候选。"""


def validate_request_edges(db, request: 'CorrectionRequest') -> None:
    """待撤/必保候选必须是该版对当前仍有效的候选，且二者不相交。"""
    active = load_pair_set(db, request.key)
    if active is None:
        raise CorrectionRequestError('找不到该版对的对照材料。')
    active_edges = set(active.edges)
    unknown = [edge for edge in (*request.withdrawn, *request.kept_edges)
               if edge not in active_edges]
    if unknown:
        raise CorrectionRequestError('待撤或必保候选不存在或已撤除。')
    if request.withdrawn & request.kept_edges:
        raise CorrectionRequestError('同一条候选不能同时待撤和必保。')
    if not request.withdrawn:
        raise CorrectionRequestError('至少选择一条待撤候选。')


@dataclass(frozen=True)
class CorrectionRequest:
    key: PairKey
    reason: str
    withdrawn: frozenset[CandidateEdge]
    kept_edges: frozenset[CandidateEdge]


@dataclass(frozen=True)
class CorrectionApproval:
    request: CorrectionRequest
    # 编辑批准的逐轮撤销实例 sequence，以及必保实例 sequence。
    revoked_sequences: dict[str, tuple[int, ...]]
    kept_sequences: dict[str, tuple[int, ...]]


@dataclass(frozen=True)
class CorrectionOutcome:
    status: str  # preview | conflict | applied | stale
    preview: planning.CorrectionPreview
    record_id: int | None = None
    messages: tuple[str, ...] = field(default_factory=tuple)


def preview_correction(db: sqlite3.Connection, request: CorrectionRequest) -> CorrectionOutcome:
    validate_request_edges(db, request)
    preview = planning.build_preview(
        db, request.key, request.reason, request.withdrawn, request.kept_edges)
    return CorrectionOutcome('preview' if preview.feasible else 'conflict', preview)


def _approval_matches(
    preview: planning.CorrectionPreview, approval: CorrectionApproval
) -> tuple[bool, str]:
    if preview.withdrawn_edges != tuple(sorted(approval.request.withdrawn,
                                               key=planning._edge_sort_key)):
        return False, '待撤候选与预览不一致。'
    current_rounds = {plan.round_id for plan in preview.plans}
    if set(approval.revoked_sequences) != current_rounds or set(approval.kept_sequences) != current_rounds:
        return False, '已登记校对轮发生变化，需要重新预览。'
    plan_by_round = {plan.round_id: plan for plan in preview.plans}
    for round_id, sequences in approval.revoked_sequences.items():
        plan = plan_by_round[round_id]
        # 拟撤实例必须仍是本人所见、且仍需要撤销的同一批实例。
        current_revoke = {item.sequence for item in plan.revoke_instances}
        if set(sequences) != current_revoke:
            return False, f'校对轮 {round_id} 的拟撤确认与预览不一致。'
    for round_id, sequences in approval.kept_sequences.items():
        plan = plan_by_round[round_id]
        # 必保是承诺下界：批准时所见的必保实例必须仍然保留；
        # 期间补签的兼容确认允许保留（不要求集合完全相等）。
        current_keep = {item.sequence for item in plan.keep_instances}
        if not set(sequences).issubset(current_keep):
            return False, f'校对轮 {round_id} 的必保确认已无法全部保留。'
    return True, ''


def approve_correction(db: sqlite3.Connection, approval: CorrectionApproval) -> CorrectionOutcome:
    request = approval.request
    with transaction(db, write=True):
        validate_request_edges(db, request)
        # 重新按现况规划：候选、轮次和确认实例的任何变化都在这里体现。
        preview = planning.build_preview(
            db, request.key, request.reason, request.withdrawn, request.kept_edges)
        if not preview.feasible:
            return CorrectionOutcome('conflict', preview)
        ok, message = _approval_matches(preview, approval)
        if not ok:
            return CorrectionOutcome('stale', preview, messages=(message,))
        # 每项撤销仍必要（包含极小）。
        old_revision_sources = tuple(
            cue.ref for cue in get_revision(
                db, request.key.track, request.key.old).in_original_order()
        )
        for plan in preview.plans:
            if not planning.is_minimal(old_revision_sources, preview.material_edges, plan):
                return CorrectionOutcome(
                    'stale', preview,
                    messages=(f'校对轮 {plan.round_id} 的撤销项已不再必要，需要重新预览。',))
        created_at = datetime.now(timezone.utc).isoformat()
        record_id = apply_correction(
            db, request.key, request.reason, created_at, preview.withdrawn_edges,
            {plan.round_id: tuple(item.sequence for item in plan.revoke_instances)
             for plan in preview.plans},
            {plan.round_id: tuple(item.sequence for item in plan.keep_instances)
             for plan in preview.plans},
        )
    return CorrectionOutcome('applied', preview, record_id=record_id)
