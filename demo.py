import json
from pathlib import Path
from tempfile import TemporaryDirectory

from comparison.evidence import EditorialEvidence
from comparison.intake import register_pair
from comparison.pairs import PairKey
from desk.http import connect_database, initialize_database
from release.publish import publish_proof
from review.history import list_confirmations, register_review_round
from review.notes import record_note
from samples.browser import Browser, choice_form, proof_number, running_desk
from transcript.importer import CueInput, import_revision
from transcript.revisions import CueRef


SAMPLES = Path(__file__).resolve().parent / 'samples'


def load_sample(name: str = 'exhibition.json') -> dict:
    return json.loads((SAMPLES / name).read_text(encoding='utf-8'))


def import_sample_revision(db, data: dict, revision: str):
    return import_revision(db, data['track'], revision,
                           [CueInput(*entry) for entry in data['revisions'][revision]])


def install_sample_pair(db, data: dict, old: str, new: str):
    key = PairKey(data['track'], old, new)
    return register_pair(db, key, [EditorialEvidence(key.edge(source, target), text)
                                   for source, target, text in data['pairs'][new]])


def start_sample(db, data: dict) -> None:
    register_review_round(db, data['round'], data['track'])
    import_sample_revision(db, data, 'r1')
    for cue_id, text in data['notes']:
        record_note(db, CueRef(data['track'], 'r1', cue_id), text)


def _check(actual, expected, label: str) -> None:
    if actual != expected:
        raise AssertionError(f'{label}：预期 {expected!r}，实得 {actual!r}')


def run_day(path: Path, data: dict, expected: dict) -> tuple[dict, dict]:
    round_id = data['round']
    initialize_database(path)
    with connect_database(path) as db:
        start_sample(db, data)
        original = publish_proof(db, round_id, 'r1')
        _check(original.status, 'published', '底稿发行')
        import_sample_revision(db, data, 'r2')
        install_sample_pair(db, data, 'r1', 'r2')

    with running_desk(path) as origin:
        first, second = Browser(origin), Browser(origin)
        first_page = first.open_pair(round_id, 'r1', 'r2')
        second_page = second.open_pair(round_id, 'r1', 'r2')
        _check((first_page.status, second_page.status), (200, 200), '打开两个对照页')
        _check(first.publish(round_id).status, 409, '歧义稿待复核')
        original_first = first.visit(f'/proofs/{original.number}/subtitles')
        _check(original_first.status, 200, '底稿首次领取')
        accepted = first.submit(choice_form(first_page.body, 'A'), 'X')
        _check(accepted.status, 200, '甲页确认')

        with connect_database(path) as db:
            import_sample_revision(db, data, 'r3')
            install_sample_pair(db, data, 'r2', 'r3')
        conflict = second.submit(choice_form(second_page.body, 'C'), 'Y')
        with connect_database(path) as db:
            recorded = [[choice.pair.old, choice.pair.new, choice.edge.source.cue_id, choice.edge.target.cue_id]
                        for choice in list_confirmations(db, round_id)]
        retry = second.submit(choice_form(conflict.body, 'C'), 'Z')
        observed = {'conflict_status': conflict.status, 'recorded_after_conflict': recorded,
                    'retry_status': retry.status}
        _check(observed, expected['review'], '双页接续裁决')
        issued = proof_number(first.publish(round_id))
        fresh = first.visit(f'/proofs/{issued}/subtitles')
        _check(fresh.status, 200, '新校样首次领取')

    with running_desk(path) as origin:
        rehearsal = Browser(origin)
        archived = rehearsal.visit(f'/proofs/{original.number}/subtitles')
        final = rehearsal.visit(f'/proofs/{issued}/subtitles')
        printed = rehearsal.visit(f'/proofs/{issued}/print')
        _check(archived, original_first, '重开后原号内容')
        _check(final, fresh, '重开后新号内容')
        _check(printed.status, 200, '领取打印校样')
        for text in ('原出处 dock / r1 / A', '原出处 dock / r1 / B', '原出处 dock / r1 / C'):
            if text not in printed.body:
                raise AssertionError(f'打印校样缺少出处 {text}')
        old_data, final_data = archived.json(), final.json()
        delivery = {
            'old_revision': old_data['revision'],
            'old_cues': [row['cue_id'] for row in old_data['rows']],
            'new_revision': final_data['revision'],
            'rows': [[row['cue_id'], note['source']['revision'], note['source']['cue_id'], note['text']]
                     for row in final_data['rows'] for note in row['notes']],
        }
        _check(delivery, expected['delivery'], '新旧发行出处')
    return observed, delivery


def main() -> None:
    data, expected = load_sample(), load_sample('expected.json')
    with TemporaryDirectory(prefix='east-bridge-demo-') as directory:
        observed, delivery = run_day(Path(directory) / 'proofs.sqlite3', data, expected)
    evidence = {
        'case_id': 'v6',
        'input': {'pairs': data['pairs'], 'submissions': [['A', 'X'], ['C', 'Y'], ['C', 'Z']]},
        'expected': expected['review'],
        'actual': observed,
        'downstream_expected': expected['delivery'],
        'downstream_actual': delivery,
        'code_paths': ['desk/choice_form.py', 'desk/http.py', 'review/decisions.py',
                       'review/eligibility.py', 'release/publish.py', 'release/archive.py'],
        'oracle': '手算 A 取 X 后 B 只能取 Y，C 只能取 Z。后续只有 X→U、Y→V、Z→W。',
    }
    print('POINTWISE_SCENARIO ' + json.dumps(evidence, ensure_ascii=False, sort_keys=True))


if __name__ == '__main__':
    main()
