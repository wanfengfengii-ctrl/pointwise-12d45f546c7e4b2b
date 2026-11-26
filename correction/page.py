"""勘误页的上下文装配与 HTML 渲染。"""
from dataclasses import dataclass
from html import escape
from urllib.parse import urlencode

from comparison.evidence import load_pair_evidence
from comparison.pairs import PairKey, load_pair_set
from comparison.views import PairView, build_pair_view
from correction.forms import EDGE_SEP
from correction.planning import CorrectionPreview, list_track_rounds
from correction.service import CorrectionOutcome, CorrectionRequest
from correction.storage import WithdrawnEdge, list_correction_records, list_withdrawn_edges
from desk.proof_page import page, round_link
from review.history import ConfirmationInstance, list_confirmation_instances
from transcript.revisions import Cue


@dataclass(frozen=True)
class CorrectionContext:
    key: PairKey
    comparison: PairView
    evidence: dict
    withdrawn: tuple[WithdrawnEdge, ...]
    rounds: tuple[str, ...]
    confirmations: dict[str, tuple[ConfirmationInstance, ...]]
    records: tuple


def load_correction_context(db, key: PairKey) -> CorrectionContext | None:
    comparison = build_pair_view(db, key)
    if comparison is None:
        return None
    # 勘误页需要看到已撤候选本身，单独读取全量边和已撤标记。
    full_pair = load_pair_set(db, key, include_withdrawn=True)
    evidence = load_pair_evidence(db, key)
    withdrawn = list_withdrawn_edges(db, key)
    rounds = list_track_rounds(db, key.track)
    confirmations = {
        round_id: tuple(item for item in list_confirmation_instances(db, round_id)
                        if item.choice.pair == key)
        for round_id in rounds
    }
    records = list_correction_records(db, key)
    return CorrectionContext(key, comparison, evidence, withdrawn, rounds,
                             confirmations, records)


_CONFLICT_TEXT = {
    'no_pair': '找不到该版对的对照材料。',
    'keep_edge_withdrawn': '必保确认指向已撤除的候选，无法保留。',
    'keep_inconsistent': '所选必保确认不能同时成立（共用原出现或替代出现）。',
    'keep_unfeasible': '必保承诺无法在剩余候选中形成完整对应。',
    'no_material_matching': '撤去候选后连不带确认的完整对应也做不到。',
}


def correction_link(round_id: str, key: PairKey) -> str:
    return '/correction?' + urlencode({'round': round_id, 'old': key.old, 'new': key.new})


def _edge_token(edge) -> str:
    return f'{edge.source.cue_id}{EDGE_SEP}{edge.target.cue_id}'


def _checkbox(name: str, value: str, label: str, *, checked: bool = False,
              disabled: bool = False, extra: str = '') -> str:
    attrs = ['type="checkbox"', f'name="{escape(name)}"', f'value="{escape(value)}"']
    if checked:
        attrs.append('checked')
    if disabled:
        attrs.append('disabled')
    return f'<label {extra}><input {" ".join(attrs)}> {escape(label)}</label>'


def _cue_map(comparison: PairView) -> tuple[dict[str, Cue], dict[str, Cue]]:
    return ({cue.ref.cue_id: cue for cue in comparison.old.in_original_order()},
            {cue.ref.cue_id: cue for cue in comparison.new.in_original_order()})


def _render_material(context: CorrectionContext, request: CorrectionRequest | None) -> str:
    old_cues, new_cues = _cue_map(context.comparison)
    withdrawn_ids = {(item.edge.source.cue_id, item.edge.target.cue_id)
                     for item in context.withdrawn}
    active_rows = []
    withdrawn_rows = []
    for row in context.comparison.rows:
        for target, evidence_text in row.candidates:
            token = (row.source.ref.cue_id, target.ref.cue_id)
            label = f'{row.source.ref.cue_id} → {target.ref.cue_id}'
            is_withdrawn = token in withdrawn_ids
            checked = request is not None and context.key.edge(*token) in request.withdrawn
            box = _checkbox('withdraw', _edge_token(context.key.edge(*token)),
                            f'撤除 {label}', checked=checked, disabled=is_withdrawn,
                            extra=f'data-edge="{escape(label)}"')
            entry = (f'<li data-candidate="{escape(label)}">{box} '
                     f'<span class="evidence">原依据：{escape(evidence_text)}</span></li>')
            (withdrawn_rows if is_withdrawn else active_rows).append((token, entry))
    for item in context.withdrawn:
        token = (item.edge.source.cue_id, item.edge.target.cue_id)
        withdrawn_rows.append((token, (
            f'<li data-candidate="{escape(token[0])} → {escape(token[1])}" data-status="withdrawn">'
            f'已撤除 {escape(token[0])} → {escape(token[1])} '
            f'<span class="evidence">原依据：{escape(context.evidence.get(item.edge, ""))}</span> '
            f'<span class="reason">勘误原因：{escape(item.reason)}</span></li>'
        )))
    active = ''.join(entry for _, entry in sorted(active_rows)) or '<p>当前没有有效候选。</p>'
    retired = ''.join(entry for _, entry in sorted(set(withdrawn_rows)))
    retired_block = (f'<section><h2>已撤除候选</h2><ul data-status="withdrawn-list">{retired}</ul></section>'
                     if retired else '')
    return (f'<section><h2>候选与原依据</h2><ul data-status="active-candidates">{active}</ul>'
            f'{retired_block}</section>')


def _render_round_confirmations(context: CorrectionContext,
                                request: CorrectionRequest | None) -> str:
    blocks = []
    for round_id in context.rounds:
        items = []
        for instance in context.confirmations[round_id]:
            edge = instance.choice.edge
            label = f'{edge.source.cue_id} → {edge.target.cue_id}'
            checked = request is not None and edge in request.kept_edges
            box = _checkbox('keep', _edge_token(edge), f'必保 {label}',
                            checked=checked, extra=f'data-keep="{escape(round_id)}"')
            items.append(f'<li data-instance="{instance.sequence}">{box}</li>')
        body = ''.join(items) or '<p>该轮在这个版对上暂无正式确认。</p>'
        blocks.append(f'<section data-round="{escape(round_id)}"><h3>校对轮 {escape(round_id)} '
                      f'正式确认</h3><ul>{body}</ul></section>')
    return f'<section><h2>各轮必保确认</h2>{"".join(blocks)}</section>'


def _render_preview(preview: CorrectionPreview) -> str:
    if preview.conflicts:
        messages = ''.join(
            f'<li data-conflict-round="{escape(conflict.round_id)}">'
            f'{escape(conflict.round_id or "版对")}：{escape(_CONFLICT_TEXT.get(conflict.reason, conflict.reason))}</li>'
            for conflict in preview.conflicts
        )
        return (f'<section data-status="conflict" data-conflict="1"><h2>预览冲突</h2>'
                f'<p>以下冲突使勘误无法批准，已保留你的输入：</p><ul>{messages}</ul></section>')
    plan_blocks = []
    for plan in preview.plans:
        revoked = ''.join(
            f'<li data-revoked="{escape(plan.round_id)}-{item.sequence}">'
            f'{escape(item.choice.edge.source.cue_id)} → {escape(item.choice.edge.target.cue_id)}'
            f'（实例 {item.sequence}）</li>'
            for item in plan.revoke_instances
        ) or '<li>本轮撤销零项</li>'
        kept = ''.join(
            f'<li>{escape(item.choice.edge.source.cue_id)} → {escape(item.choice.edge.target.cue_id)}'
            f'（实例 {item.sequence}）</li>'
            for item in plan.keep_instances
        ) or '<li>无必保项</li>'
        plan_blocks.append(
            f'<section data-plan-round="{escape(plan.round_id)}"><h3>校对轮 {escape(plan.round_id)}</h3>'
            f'<p>拟撤确认：</p><ul>{revoked}</ul><p>保留确认：</p><ul>{kept}</ul></section>')
    hidden = []
    key = preview.key
    # 显式逐轮覆盖标记：即使某轮撤销零项，批准表单仍声明该轮已核定。
    for plan in preview.plans:
        hidden.append(f'<input type="hidden" name="round" value="{escape(plan.round_id)}">')
    for edge in preview.withdrawn_edges:
        hidden.append(f'<input type="hidden" name="withdraw" value="{escape(_edge_token(edge))}">')
    for plan in preview.plans:
        for item in plan.revoke_instances:
            hidden.append(f'<input type="hidden" name="revoke_instance" '
                          f'value="{escape(plan.round_id)}{EDGE_SEP}{item.sequence}">')
        for item in plan.keep_instances:
            hidden.append(f'<input type="hidden" name="keep_instance" '
                          f'value="{escape(plan.round_id)}{EDGE_SEP}{item.sequence}">')
    for edge in _kept_edges(preview):
        hidden.append(f'<input type="hidden" name="keep" value="{escape(_edge_token(edge))}">')
    common = (f'<input type="hidden" name="track" value="{escape(key.track)}">'
              f'<input type="hidden" name="old" value="{escape(key.old)}">'
              f'<input type="hidden" name="new" value="{escape(key.new)}">'
              f'<input type="hidden" name="reason" value="{escape(preview.reason)}">'
              f'<input type="hidden" name="approved" value="1">')
    return (f'<section data-status="preview"><h2>撤销预览（逐轮拟撤确认）</h2>'
            f'{"".join(plan_blocks)}'
            f'<form method="post" action="/correction/approve" data-status="approval-form">'
            f'{common}{"".join(hidden)}'
            '<p>批准只会撤销上列确认实例；调整待撤候选或必保项后请重新预览。</p>'
            '<button type="submit">明确批准并整组生效</button></form></section>')


def _kept_edges(preview: CorrectionPreview):
    edges = set()
    for plan in preview.plans:
        for item in plan.keep_instances:
            edges.add(item.choice.edge)
    return tuple(sorted(edges, key=lambda edge: (edge.source.cue_id, edge.target.cue_id)))


def _render_journal(context: CorrectionContext) -> str:
    if not context.records:
        return ''
    items = []
    for record in context.records:
        rounds = ''.join(
            f'<li>{escape(round_id)}：撤销实例 {escape(", ".join(map(str, sequences)))}</li>'
            for round_id, sequences in record.revoked_sequences.items()
        )
        items.append(f'<li data-record="{record.record_id}">勘误 {record.record_id} · '
                     f'原因：{escape(record.reason)}<ul>{rounds}</ul></li>')
    return f'<section><h2>勘误记录（原依据与原因）</h2><ul>{"".join(items)}</ul></section>'


def render_correction_page(
    context: CorrectionContext,
    *,
    request: CorrectionRequest | None = None,
    outcome: CorrectionOutcome | None = None,
    status: str = '',
    message: str = '',
) -> str:
    key = context.key
    notice = (f'<p class="notice" role="status" data-status="{escape(status)}">{escape(message)}</p>'
              if message else '')
    common = (f'<input type="hidden" name="track" value="{escape(key.track)}">'
              f'<input type="hidden" name="old" value="{escape(key.old)}">'
              f'<input type="hidden" name="new" value="{escape(key.new)}">')
    reason_value = escape(request.reason) if request is not None else ''
    form = (
        f'<form method="post" action="/correction/preview" data-status="correction-form">{common}'
        f'<p><label>勘误原因 <textarea name="reason" required rows="3" maxlength="2000">'
        f'{reason_value}</textarea></label></p>'
        f'{_render_material(context, request)}'
        f'{_render_round_confirmations(context, request)}'
        '<p><button type="submit">预览撤销清单</button></p></form>'
    )
    preview_html = _render_preview(outcome.preview) if outcome is not None else ''
    stale_messages = ''.join(f'<p>{escape(item)}</p>' for item in outcome.messages) \
        if outcome is not None and outcome.status == 'stale' else ''
    content = (
        f'<nav><a href="{escape(round_link(context.rounds[0])) if context.rounds else "#"}">返回校对轮</a> '
        f'· <a href="{escape("/desk?" + urlencode({"round": context.rounds[0] if context.rounds else "", "old": key.old, "new": key.new}))}">原校对页</a></nav>'
        f'<h1>版对勘误 {escape(key.old)} → {escape(key.new)}</h1>'
        f'<p>音轨 {escape(key.track)}</p>{notice}{stale_messages}{preview_html}{form}{_render_journal(context)}'
    )
    return page('版对勘误', content)


def render_correction_applied(context: CorrectionContext, outcome: CorrectionOutcome) -> str:
    record_id = outcome.record_id
    plans = ''.join(
        f'<li data-applied-round="{escape(plan.round_id)}">{escape(plan.round_id)}：'
        f'撤销 {len(plan.revoke_instances)} 项确认，保留 {len(plan.keep_instances)} 项。</li>'
        for plan in outcome.preview.plans
    )
    content = (
        f'<h1 data-status="applied">勘误已生效 · 记录 {record_id}</h1>'
        f'<ul>{plans}</ul><p>已撤候选不再参与旧表单确认或发行资格；'
        '原依据和勘误原因保留在勘误页。</p>'
        f'<p><a href="{escape(correction_link(context.rounds[0], context.key))}">返回勘误页</a></p>'
    )
    return page('勘误已生效', content)
