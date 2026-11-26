from collections.abc import Iterable
from html import escape
from urllib.parse import parse_qs

from comparison.pairs import PairKey
from review.history import ReviewChoice
from transcript.revisions import Cue, validate_identifier


class ChoiceFormError(ValueError):
    pass


def hidden_field(name: str, value: str) -> str:
    return f'<input type="hidden" name="{escape(name)}" value="{escape(value)}">'


def cue_label(cue: Cue) -> str:
    return (f'第 {cue.ordinal} 条 · {cue.ref.cue_id} · '
            f'{cue.interval.start_ms}–{cue.interval.end_ms} ms · {cue.text}')


def render_choice_form(round_id: str, pair: PairKey, source: Cue, targets: Iterable[Cue]) -> str:
    options = []
    for target in targets:
        cue_id = escape(target.ref.cue_id)
        options.append(f'<option value="{cue_id}" data-cue="{cue_id}">{escape(cue_label(target))}</option>')
    if not options:
        return ''
    source_id = escape(source.ref.cue_id)
    fields = {
        'round': round_id, 'track': pair.track, 'old': pair.old, 'new': pair.new,
        'source': source.ref.cue_id,
    }
    hidden = ''.join(hidden_field(name, value) for name, value in fields.items())
    return (f'<form method="post" action="/confirm" data-source="{source_id}">{hidden}'
            '<label>替代出现 <select required name="target">'
            '<option value="" disabled selected>请选择</option>'
            + ''.join(options) + '</select></label> <button>确认对应</button></form>')


def parse_fields(encoded: str, names: tuple[str, ...]) -> dict[str, str]:
    try:
        fields = parse_qs(encoded, keep_blank_values=True, strict_parsing=True,
                          encoding='utf-8', errors='strict', max_num_fields=len(names))
        if set(fields) != set(names) or any(len(values) != 1 for values in fields.values()):
            raise ValueError('表单字段缺失或重复')
        result = {name: fields[name][0] for name in names}
        for name, value in result.items():
            validate_identifier(value, name)
    except ValueError as error:
        raise ChoiceFormError(str(error)) from error
    return result


def parse_choice_form(encoded: str) -> ReviewChoice:
    fields = parse_fields(encoded, ('round', 'track', 'old', 'new', 'source', 'target'))
    pair = PairKey(fields['track'], fields['old'], fields['new'])
    return ReviewChoice(fields['round'], pair, pair.edge(fields['source'], fields['target']))
