import json
import re
from contextlib import contextmanager
from dataclasses import dataclass, field
from html.parser import HTMLParser
from http.cookiejar import CookieJar
from http.server import ThreadingHTTPServer
from threading import Thread
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPCookieProcessor, build_opener

from desk.http import build_handler, initialize_database


@contextmanager
def running_desk(path):
    initialize_database(path)
    with ThreadingHTTPServer(('127.0.0.1', 0), build_handler(path)) as server:
        thread = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
        thread.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}'
        finally:
            server.shutdown()
            thread.join(timeout=5)
            if thread.is_alive():
                raise RuntimeError('环回工作台没有停止')


@dataclass(frozen=True)
class Response:
    status: int
    body: str

    def json(self) -> dict:
        return json.loads(self.body)


class Browser:
    def __init__(self, origin: str):
        self.origin = origin
        self.opener = build_opener(HTTPCookieProcessor(CookieJar()))

    def visit(self, path: str, fields: dict[str, str] | None = None) -> Response:
        payload = urlencode(fields).encode('ascii') if fields is not None else None
        try:
            response = self.opener.open(self.origin + path, data=payload, timeout=5)
        except HTTPError as error:
            response = error
        with response:
            return Response(response.code, response.read().decode('utf-8'))

    def open_pair(self, round_id: str, old: str, new: str) -> Response:
        return self.visit('/desk?' + urlencode({'round': round_id, 'old': old, 'new': new}))

    def submit(self, form: 'Form', target: str | None = None) -> Response:
        fields = form.fields.copy()
        if target is not None:
            fields['target'] = form.options[target]
        return self.visit(form.action, fields)

    def publish(self, round_id: str) -> Response:
        overview = self.visit('/round?' + urlencode({'round': round_id}))
        if overview.status != 200:
            raise AssertionError(f'打开轮次失败：HTTP {overview.status}')
        return self.submit(next(form for form in extract_forms(overview.body) if form.action == '/publish'))


@dataclass
class Form:
    action: str
    source: str | None
    fields: dict[str, str] = field(default_factory=dict)
    options: dict[str, str] = field(default_factory=dict)


class _FormParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.forms = []
        self.current = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'form' and attrs.get('method', '').lower() == 'post':
            self.current = Form(attrs['action'], attrs.get('data-source'))
            self.forms.append(self.current)
        if self.current is None:
            return
        if tag == 'input' and attrs.get('type') == 'hidden':
            self.current.fields[attrs['name']] = attrs['value']
        if tag == 'option' and 'data-cue' in attrs and 'disabled' not in attrs:
            self.current.options[attrs['data-cue']] = attrs['value']

    def handle_endtag(self, tag):
        if tag == 'form':
            self.current = None


def extract_forms(body: str) -> list[Form]:
    parser = _FormParser()
    parser.feed(body)
    parser.close()
    return parser.forms


def choice_form(body: str, source: str) -> Form:
    return next(form for form in extract_forms(body) if form.action == '/confirm' and form.source == source)


def proof_number(response: Response) -> int:
    match = re.search(r'data-proof="([0-9]+)"', response.body)
    if response.status != 201 or match is None:
        raise AssertionError(f'没有实际发行号：HTTP {response.status}')
    return int(match.group(1))
