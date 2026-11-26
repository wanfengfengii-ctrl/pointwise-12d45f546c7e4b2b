from html import escape

from release.sheet import ProofSnapshot


def render_printable_proof(proof: ProofSnapshot, number: int) -> str:
    rows = []
    for row in proof.rows:
        notes = ''.join(
            f'<li data-note-id="{note.note_id}">{escape(note.text)} '
            f'<small>原出处 {escape(note.source.track)} / {escape(note.source.revision)} / '
            f'{escape(note.source.cue_id)}</small></li>'
            for note in row.notes
        )
        note_list = f'<ul>{notes}</ul>' if notes else ''
        rows.append(f'<li data-cue="{escape(row.cue_id)}">'
                    f'<strong>{escape(row.text)}</strong> <small>{escape(row.cue_id)} · '
                    f'{row.interval.start_ms}–{row.interval.end_ms} ms</small>{note_list}</li>')
    return ('<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
            f'<title>排演校样 {number}</title>'
            '<style>body{max-width:52rem;margin:2rem auto;padding:0 1rem;font:17px/1.6 system-ui,sans-serif}'
            'ol>li{margin-bottom:.8rem;break-inside:avoid}small{color:#3b413b}'
            '@media print{body{margin:0;padding:0}}</style>'
            f'<main><h1>排演校样 {number}</h1><p>音轨 {escape(proof.track)} · '
            f'稿版 {escape(proof.revision)}</p><ol>{"".join(rows)}</ol></main></html>')
