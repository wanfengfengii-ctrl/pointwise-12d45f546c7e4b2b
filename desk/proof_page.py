from html import escape
from urllib.parse import urlencode

from comparison.views import ComparisonRow
from desk.choice_form import cue_label, hidden_field, render_choice_form
from desk.worklist import DeskContext, RoundOverview
from transcript.revisions import Cue


_STYLES = '''
:root{color-scheme:light;font:17px/1.55 system-ui,sans-serif;color:#222b23;background:#f7f5ec}
body{max-width:68rem;margin:auto;padding:1.5rem} a{color:#1e5446} h1,h2,h3{line-height:1.25}
article,section{border-top:1px solid #c5cabe;padding:0.8rem 0} .notice{padding:0.8rem;background:#e3eee6}
[data-status=pending]{background:#f6e6b8} form{margin:0.75rem 0} select,button{font:inherit;padding:.35rem;max-width:100%}
button{background:#285646;color:white;border:0;border-radius:.2rem;cursor:pointer} .evidence,.note{color:#414d42}
'''

_REASONS = {
    'missing_pair': '本轮还有相邻版对照未登记。',
    'no_full_matching': '本轮候选无法覆盖全部原出现。',
    'inconsistent_history': '本轮正式记录无法接续。',
}


def page(title: str, content: str) -> str:
    return (f'<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{escape(title)}</title><style>{_STYLES}</style><main>{content}</main></html>')


def round_link(round_id: str) -> str:
    return '/round?' + urlencode({'round': round_id})


def correction_link(round_id: str, key) -> str:
    return '/correction?' + urlencode({'round': round_id, 'old': key.old, 'new': key.new})


def _notes(context: DeskContext, cue: Cue) -> str:
    return ''.join(
        f'<div class="note" data-note-id="{note.note_id}">'
        f'备注（{escape(cue.ref.revision)} / {escape(cue.ref.cue_id)}）：{escape(note.text)}</div>'
        for note in context.notes.get(cue.ref, ())
    )


def _source_row(context: DeskContext, row: ComparisonRow, supported: set) -> str:
    candidates = ''.join(
        f'<li data-target="{escape(target.ref.cue_id)}">{escape(cue_label(target))} '
        f'<span class="evidence">{escape(evidence)}</span></li>'
        for target, evidence in row.candidates
    )
    targets = [target for target, _ in row.candidates if (row.source.ref, target.ref) in supported]
    form = render_choice_form(context.review_round.round_id, context.comparison.key, row.source, targets)
    material = f'<ul>{candidates}</ul>' if candidates else '<p>暂无候选对应。</p>'
    return (f'<article data-source="{escape(row.source.ref.cue_id)}">'
            f'<h3>{escape(cue_label(row.source))}</h3>{_notes(context, row.source)}{material}{form}</article>')


def render_proof_page(context: DeskContext, *, status: str = '', message: str = '') -> str:
    key = context.comparison.key
    notice = f'<p class="notice" role="status" data-status="{escape(status)}">{escape(message)}</p>' if message else ''
    reason = _REASONS.get(context.reason, '')
    state = f'<p>{escape(reason)}</p>' if reason else ''
    confirmations = ''.join(
        f'<li>{escape(choice.pair.old)} → {escape(choice.pair.new)}：'
        f'{escape(choice.edge.source.cue_id)} → {escape(choice.edge.target.cue_id)}</li>'
        for choice in context.confirmations
    )
    history = f'<ul>{confirmations}</ul>' if confirmations else '<p>暂无正式确认。</p>'
    supported = {(edge.source, edge.target) for edge in context.options}
    sources = ''.join(_source_row(context, row, supported) for row in context.comparison.rows)
    targets = ''.join(
        f'<li data-cue="{escape(cue.ref.cue_id)}">{escape(cue_label(cue))}{_notes(context, cue)}</li>'
        for cue in context.comparison.new.in_original_order()
    )
    content = (
        f'<nav><a href="{escape(round_link(context.review_round.round_id))}">本轮稿件与发行</a> · '
        f'<a href="{escape(correction_link(context.review_round.round_id, key))}">版对勘误</a></nav>'
        f'<h1>字幕对照 {escape(key.old)} → {escape(key.new)}</h1>'
        f'<p>音轨 {escape(key.track)} · 当前稿 {escape(context.current.revision)}</p>{notice}{state}'
        f'<section><h2>正式确认</h2>{history}</section>'
        f'<section><h2>原稿与编辑候选</h2>{sources or "<p>原稿没有字幕出现。</p>"}</section>'
        f'<section><h2>替代稿原序</h2><ol id="target-revision">{targets}</ol></section>'
    )
    return page('字幕对照', content)


def render_unavailable_page(message: str = '找不到指定版对，当前不可复核。') -> str:
    return page('不可复核', f'<h1 data-status="unavailable">不可复核</h1><p>{escape(message)}</p>')


def render_round_page(overview: RoundOverview) -> str:
    review_round = overview.review_round
    title = f'校对轮 {review_round.round_id}'
    links = []
    for old, new in zip(overview.chain, overview.chain[1:]):
        query = urlencode({'round': review_round.round_id, 'old': old.revision, 'new': new.revision})
        correction = urlencode({'round': review_round.round_id,
                                'old': old.revision, 'new': new.revision})
        links.append(f'<li><a href="{escape("/desk?" + query)}">'
                     f'{escape(old.revision)} → {escape(new.revision)}</a> '
                     f'(<a href="{escape("/correction?" + correction)}">版对勘误</a>)</li>')
    if not overview.chain:
        return page(title, f'<h1>{escape(title)}</h1><p>该音轨尚未登记稿件。</p>')
    current = overview.chain[-1]
    fields = hidden_field('round', review_round.round_id) + hidden_field('revision', current.revision)
    comparisons = f'<ul>{"".join(links)}</ul>' if links else '<p>本轮目前只有初稿。</p>'
    return page(title, f'<h1>{escape(title)}</h1><p>音轨 {escape(review_round.track)} · '
                f'当前稿 {escape(current.revision)}</p>{comparisons}'
                f'<form method="post" action="/publish">{fields}<button>发行当前稿</button></form>')
