from html import escape

from desk.proof_page import page, render_proof_page, render_unavailable_page, round_link
from desk.worklist import DeskContext
from release.publish import PublishOutcome
from review.decisions import ConfirmationOutcome


def render_confirmation_outcome(outcome: ConfirmationOutcome, context: DeskContext | None) -> str:
    if outcome.status == 'unavailable' or context is None:
        return render_unavailable_page('找不到这次提交所指的校对轮或候选。')
    edge = outcome.choice.edge
    selected = f'{edge.source.revision} / {edge.source.cue_id} → {edge.target.revision} / {edge.target.cue_id}'
    if outcome.status == 'confirmed':
        return render_proof_page(context, status='confirmed', message=f'已确认 {selected}')
    return render_proof_page(context, status='pending',
                             message=f'待复核：{selected} 无法与本轮正式确认共同延续到当前稿。')


def render_publish_outcome(round_id: str, outcome: PublishOutcome) -> str:
    back = f'<p><a href="{escape(round_link(round_id))}">返回本轮稿件</a></p>'
    if outcome.status == 'published':
        number = outcome.number
        return page('已发行', f'<h1 data-proof="{number}">校样已发行 · {number}</h1>'
                    f'<p><a href="/proofs/{number}/subtitles">领取字幕</a> '
                    f'<a href="/proofs/{number}/print">打印校样</a></p>{back}')
    if outcome.status == 'unavailable':
        return page('稿件不可用', f'<h1>指定稿件不可用</h1><p>请核对本轮当前稿。</p>{back}')
    reasons = {
        'missing_pair': '还有相邻版对照未登记。',
        'no_full_matching': '候选无法形成完整对应。',
        'ambiguous_notes': '仍有批注可能落到不同出现。',
    }
    message = reasons.get(outcome.reason, '请核对本轮正式记录。')
    return page('发行待复核', f'<h1 data-status="pending">发行待复核</h1><p>{escape(message)}</p>{back}')
