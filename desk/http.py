import argparse
import json
import re
import sqlite3
from contextlib import closing, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from comparison.evidence import initialize_evidence
from comparison.pairs import initialize_pairs
from correction.forms import parse_approval_form, parse_correction_form
from correction.page import (
    load_correction_context,
    render_correction_applied,
    render_correction_page,
)
from correction.service import approve_correction, preview_correction
from correction.storage import initialize_corrections
from desk.choice_form import ChoiceFormError, parse_choice_form, parse_fields
from desk.outcomes import render_confirmation_outcome, render_publish_outcome
from desk.proof_page import page, render_proof_page, render_round_page, render_unavailable_page
from desk.worklist import load_desk_context, load_overview
from release.archive import initialize_archive
from release.playback import ProofNotFound, build_subtitle_output, read_proof
from release.print_view import render_printable_proof
from release.publish import publish_proof
from review.decisions import confirm_choice
from review.history import initialize_review_history, load_review_round
from review.notes import initialize_notes
from transcript.storage import initialize_transcripts, transaction


@contextmanager
def connect_database(path):
    with closing(sqlite3.connect(path, isolation_level=None)) as db:
        db.execute('PRAGMA foreign_keys = ON')
        yield db


def initialize_database(path) -> None:
    with connect_database(path) as db, transaction(db, write=True):
        initialize_transcripts(db)
        initialize_pairs(db)
        initialize_evidence(db)
        initialize_notes(db)
        initialize_review_history(db)
        initialize_archive(db)
        initialize_corrections(db)


def _get(db: sqlite3.Connection, path: str, query: str) -> tuple[int, str | dict]:
    if path == '/round':
        fields = parse_fields(query, ('round',))
        overview = load_overview(db, fields['round'])
        if overview is not None:
            return 200, render_round_page(overview)
        return 404, render_unavailable_page('找不到指定校对轮。')
    if path == '/desk':
        fields = parse_fields(query, ('round', 'old', 'new'))
        context = load_desk_context(db, fields['round'], fields['old'], fields['new'])
        if context is not None:
            return 200, render_proof_page(context)
        return 404, render_unavailable_page()
    if path == '/correction':
        fields = parse_fields(query, ('round', 'old', 'new'))
        from comparison.pairs import PairKey
        review_round = load_review_round(db, fields['round'])
        if review_round is None:
            return 404, render_unavailable_page('找不到指定校对轮。')
        key = PairKey(review_round.track, fields['old'], fields['new'])
        context = load_correction_context(db, key)
        if context is None:
            return 404, render_unavailable_page()
        return 200, render_correction_page(context)
    proof_route = re.fullmatch(r'/proofs/([0-9]{1,19})/(subtitles|print)', path)
    if proof_route:
        identifier, view = proof_route.groups()
        number = int(identifier)
        try:
            proof = read_proof(db, number)
        except ProofNotFound:
            return 404, page('校样未找到', '<h1>校样未找到</h1>')
        if view == 'subtitles':
            return 200, {'issue_number': number, **build_subtitle_output(proof)}
        return 200, render_printable_proof(proof, number)
    return 404, page('页面未找到', '<h1>页面未找到</h1>')


def _post(db: sqlite3.Connection, path: str, body: str) -> tuple[int, str]:
    if path == '/confirm':
        choice = parse_choice_form(body)
        outcome = confirm_choice(db, choice)
        if outcome.status == 'unavailable':
            return 404, render_confirmation_outcome(outcome, None)
        with transaction(db):
            context = load_desk_context(db, choice.round_id, choice.pair.old, choice.pair.new)
        status = 200 if outcome.status == 'confirmed' else 409
        return status, render_confirmation_outcome(outcome, context)
    if path == '/publish':
        fields = parse_fields(body, ('round', 'revision'))
        outcome = publish_proof(db, fields['round'], fields['revision'])
        status = {'published': 201, 'pending': 409, 'unavailable': 404}[outcome.status]
        return status, render_publish_outcome(fields['round'], outcome)
    if path == '/correction/preview':
        request = parse_correction_form(body)
        outcome = preview_correction(db, request)
        context = load_correction_context(db, request.key)
        if context is None:
            return 404, render_unavailable_page()
        status_code = 200 if outcome.preview.feasible else 200
        page_status = 'preview' if outcome.preview.feasible else 'conflict'
        message = ('预览已生成，确认逐轮拟撤清单后再批准。'
                   if outcome.preview.feasible else '存在冲突，勘误暂不可批准，输入已保留。')
        return status_code, render_correction_page(
            context, request=request, outcome=outcome, status=page_status, message=message)
    if path == '/correction/approve':
        approval = parse_approval_form(body)
        outcome = approve_correction(db, approval)
        context = load_correction_context(db, approval.request.key)
        if context is None:
            return 404, render_unavailable_page()
        if outcome.status == 'applied':
            return 200, render_correction_applied(context, outcome)
        if outcome.status == 'stale':
            return 409, render_correction_page(
                context, request=approval.request, outcome=outcome,
                status='stale', message='原批准已失效，以下是按当前现况生成的新预览，请再次明确批准。')
        return 200, render_correction_page(
            context, request=approval.request, outcome=outcome,
            status='conflict', message='存在冲突，勘误暂不可批准，输入已保留。')
    return 404, page('页面未找到', '<h1>页面未找到</h1>')


def build_handler(path) -> type[BaseHTTPRequestHandler]:
    class DeskHandler(BaseHTTPRequestHandler):
        def _send(self, status: int, body: str | dict) -> None:
            if isinstance(body, dict):
                encoding = 'application/json; charset=utf-8'
                body = json.dumps(body, ensure_ascii=False)
            else:
                encoding = 'text/html; charset=utf-8'
            payload = body.encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', encoding)
            self.send_header('Content-Length', str(len(payload)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(payload)

        def _read_form(self) -> str:
            if self.headers.get_content_type() != 'application/x-www-form-urlencoded':
                raise ChoiceFormError('须提交 URL 编码表单')
            length = int(self.headers.get('Content-Length', '0'))
            if length <= 0 or length > 65536:
                raise ChoiceFormError('表单长度无效')
            payload = self.rfile.read(length)
            if len(payload) != length:
                raise ChoiceFormError('表单尚未传输完整')
            return payload.decode('utf-8')

        def _handle(self, post: bool) -> None:
            try:
                route = urlsplit(self.path)
                with connect_database(path) as db:
                    if post:
                        response = _post(db, route.path, self._read_form())
                    else:
                        with transaction(db):
                            response = _get(db, route.path, route.query)
            except (ChoiceFormError, UnicodeError, ValueError):
                response = 400, page('提交无效', '<h1>请求字段无效</h1>')
            except sqlite3.Error as error:
                self.log_error('数据库操作失败: %s', error)
                response = 500, page('暂时无法处理', '<h1>暂时无法处理，请重试</h1>')
            self._send(*response)

        def do_GET(self) -> None:
            self._handle(post=False)

        def do_POST(self) -> None:
            self._handle(post=True)

    return DeskHandler


def serve(path, port: int = 8000) -> None:
    initialize_database(path)
    with ThreadingHTTPServer(('127.0.0.1', port), build_handler(path)) as server:
        print(f'字幕校样台监听 127.0.0.1:{server.server_port}', flush=True)
        server.serve_forever()


def main() -> None:
    parser = argparse.ArgumentParser(description='启动东桥字幕校样台')
    parser.add_argument('database', help='SQLite 库路径')
    parser.add_argument('--port', type=int, default=8000)
    args = parser.parse_args()
    try:
        serve(args.database, args.port)
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
